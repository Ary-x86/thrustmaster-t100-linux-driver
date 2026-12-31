// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Runs as init inside a small virtual machine and checks the force feedback
 * module against an emulated T100. The emulated wheel is a complete USB device
 * (raw_gadget on dummy_hcd) that uses the real wheel's report descriptor and
 * records every report the driver sends. No real hardware is involved.
 *
 * The kernel command line picks the scenario: t100test=main|spring|stock
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/usb/ch9.h>
#include <linux/usb/raw_gadget.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define SET_REPORT 0x09
#define GET_REPORT 0x01
#define BLOCK_LOAD 0x86

struct sent {
	long ms;
	unsigned char data[8];
	int len;
};

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static struct sent sent[8192];
static int sent_count;
static int block_load_reads;
static int stall_block_load, reply_delay_ms;
static unsigned char rdesc[1024];
static int rdesc_len;
static int gadget = -1, ep_in = -1;
static volatile int unplugging;
static pthread_t gadget_thread;
static int failures, checks;

static long now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static void msleep(int ms) { usleep(ms * 1000); }

static void check(int ok, const char *fmt, ...)
{
	va_list ap;

	printf("%s: ", ok ? "PASS" : "FAIL");
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	printf("\n");
	checks++;
	failures += !ok;
}

/* ---- emulated wheel ---- */

static const struct usb_device_descriptor device_desc = {
	.bLength = USB_DT_DEVICE_SIZE, .bDescriptorType = USB_DT_DEVICE,
	.bcdUSB = 0x0110, .bMaxPacketSize0 = 64, .idVendor = 0x044f,
	.idProduct = 0xb65a, .bcdDevice = 0x0100, .iManufacturer = 3,
	.iProduct = 1, .bNumConfigurations = 1,
};

static struct usb_endpoint_descriptor ep_desc = {
	.bLength = USB_DT_ENDPOINT_SIZE, .bDescriptorType = USB_DT_ENDPOINT,
	.bEndpointAddress = 0x81, .bmAttributes = USB_ENDPOINT_XFER_INT,
	.wMaxPacketSize = 8, .bInterval = 8,
};

struct ep0_io {
	struct usb_raw_ep_io io;
	unsigned char data[1024];
};

static void ep0_reply(int fd, const void *data, int len, int requested)
{
	struct ep0_io io = { .io = { .length = len < requested ? len : requested } };

	memcpy(io.data, data, io.io.length);
	ioctl(fd, USB_RAW_IOCTL_EP0_WRITE, &io);
}

static void ep0_ack(int fd)
{
	struct ep0_io io = { .io = { .length = 0 } };

	ioctl(fd, USB_RAW_IOCTL_EP0_READ, &io);
}

static int string_descriptor(unsigned char *out, int index)
{
	const char *text = index == 1 ? "F430 Force Feedback" : "Thrustmaster";
	int i, n = strlen(text);

	if (!index) {
		memcpy(out, "\x04\x03\x09\x04", 4);
		return 4;
	}
	out[0] = 2 + 2 * n;
	out[1] = USB_DT_STRING;
	for (i = 0; i < n; i++) {
		out[2 + 2 * i] = text[i];
		out[3 + 2 * i] = 0;
	}
	return out[0];
}

static int config_descriptor(unsigned char *out)
{
	unsigned char hid[] = { 9, 0x21, 0x10, 0x01, 33, 1, 0x22,
				rdesc_len & 0xff, rdesc_len >> 8 };
	unsigned char head[] = { 9, USB_DT_CONFIG, 34, 0, 1, 1, 0, 0x80, 40,
				 9, USB_DT_INTERFACE, 0, 0, 1, 3, 0, 0, 0 };

	memcpy(out, head, 18);
	memcpy(out + 18, hid, 9);
	memcpy(out + 27, &ep_desc, 7);
	return 34;
}

static void handle_control(int fd, const struct usb_ctrlrequest *req)
{
	unsigned char buf[512] = { 0 };
	int value = req->wValue, len = req->wLength;

	if (req->bRequest == USB_REQ_GET_DESCRIPTOR && (req->bRequestType & USB_DIR_IN)) {
		switch (value >> 8) {
		case USB_DT_DEVICE:
			ep0_reply(fd, &device_desc, sizeof(device_desc), len);
			return;
		case USB_DT_CONFIG:
			ep0_reply(fd, buf, config_descriptor(buf), len);
			return;
		case USB_DT_STRING:
			ep0_reply(fd, buf, string_descriptor(buf, value & 0xff), len);
			return;
		case 0x22:
			ep0_reply(fd, rdesc, rdesc_len, len);
			return;
		}
	} else if (req->bRequestType == 0 && req->bRequest == USB_REQ_SET_CONFIGURATION) {
		ep_in = ioctl(fd, USB_RAW_IOCTL_EP_ENABLE, &ep_desc);
		ioctl(fd, USB_RAW_IOCTL_VBUS_DRAW, 40);
		ioctl(fd, USB_RAW_IOCTL_CONFIGURE, 0);
		ep0_ack(fd);
		return;
	} else if (req->bRequestType == 0x21 && req->bRequest == SET_REPORT) {
		struct ep0_io io = { .io = { .length = len } };
		int got;

		if (reply_delay_ms)
			msleep(reply_delay_ms);
		got = ioctl(fd, USB_RAW_IOCTL_EP0_READ, &io);
		pthread_mutex_lock(&lock);
		if (got > 0 && got <= 8 && sent_count < 8192) {
			sent[sent_count].ms = now_ms();
			sent[sent_count].len = got;
			memcpy(sent[sent_count++].data, io.data, got);
		}
		pthread_mutex_unlock(&lock);
		return;
	} else if (req->bRequestType == 0xa1 && req->bRequest == GET_REPORT &&
		   (value & 0xff) == BLOCK_LOAD) {
		block_load_reads++;
		if (!stall_block_load) {
			ep0_reply(fd, "\x86\x02\x01", 3, len);
			return;
		}
	} else if (!(req->bRequestType & USB_DIR_IN)) {
		ep0_ack(fd);	/* SET_IDLE and friends */
		return;
	}
	ioctl(fd, USB_RAW_IOCTL_EP0_STALL, 0);
}

static void *gadget_loop(void *arg)
{
	int fd = (long)arg;
	struct {
		struct usb_raw_event event;
		struct usb_ctrlrequest req;
	} ev;

	for (;;) {
		memset(&ev, 0, sizeof(ev));
		ev.event.length = sizeof(ev.req);
		if (ioctl(fd, USB_RAW_IOCTL_EVENT_FETCH, &ev) < 0) {
			if (errno == EINTR && !unplugging)
				continue;
			return NULL;
		}
		if (ev.event.type == USB_RAW_EVENT_CONTROL)
			handle_control(fd, &ev.req);
	}
}

static void ignore_signal(int sig) { (void)sig; }

static void plug(void)
{
	struct usb_raw_init init = { .speed = USB_SPEED_FULL };

	strcpy((char *)init.driver_name, "dummy_udc");
	strcpy((char *)init.device_name, "dummy_udc.0");
	gadget = open("/dev/raw-gadget", O_RDWR);
	if (gadget < 0 || ioctl(gadget, USB_RAW_IOCTL_INIT, &init) ||
	    ioctl(gadget, USB_RAW_IOCTL_RUN, 0))
		check(0, "start emulated wheel: %s", strerror(errno));
	pthread_create(&gadget_thread, NULL, gadget_loop, (void *)(long)gadget);
}

static void unplug(void)
{
	struct timespec limit;

	/* The signal can arrive just before the thread blocks, so repeat it */
	unplugging = 1;
	do {
		pthread_kill(gadget_thread, SIGUSR1);
		clock_gettime(CLOCK_REALTIME, &limit);
		limit.tv_nsec += 20000000;
		if (limit.tv_nsec >= 1000000000) {
			limit.tv_sec++;
			limit.tv_nsec -= 1000000000;
		}
	} while (pthread_timedjoin_np(gadget_thread, NULL, &limit));
	unplugging = 0;
	close(gadget);
	gadget = -1;
}

static void send_input(int x, int y, int rz, int buttons)
{
	struct ep0_io io = { .io = { .ep = ep_in, .length = 8 } };
	unsigned int raw_x = x & 0x3ff;
	unsigned char *d = io.data;

	/* id, 17 buttons, 1 pad, hat (8 = centred), x:10, y:8, rz:8 */
	unsigned long long bits = (buttons & 0x1ffff) | 8ULL << 18 |
		(unsigned long long)raw_x << 22 | (unsigned long long)y << 32 |
		(unsigned long long)rz << 40;
	d[0] = 1;
	memcpy(d + 1, &bits, 6);
	io.io.length = 7;
	ioctl(gadget, USB_RAW_IOCTL_EP_WRITE, &io);
}

/* ---- helpers for the host side ---- */

static int load_module(const char *name, const char *params)
{
	char path[128];
	int fd, ret;

	snprintf(path, sizeof(path), "/modules/%s.ko", name);
	fd = open(path, O_RDONLY);
	if (fd < 0)
		return -1;
	ret = syscall(SYS_finit_module, fd, params, 0);
	close(fd);
	return ret;
}

static void write_file(const char *path, const char *text)
{
	int fd = open(path, O_WRONLY);

	if (fd < 0 || write(fd, text, strlen(text)) < 0)
		check(0, "write %s: %s", path, strerror(errno));
	close(fd);
}

static int open_wheel(void)
{
	int tries, i;

	for (tries = 0; tries < 100; tries++) {
		for (i = 0; i < 16; i++) {
			char path[32];
			struct input_id id;
			int fd;

			snprintf(path, sizeof(path), "/dev/input/event%d", i);
			fd = open(path, O_RDWR);
			if (fd < 0)
				continue;
			if (!ioctl(fd, EVIOCGID, &id) && id.vendor == 0x044f &&
			    id.product == 0xb65a)
				return fd;
			close(fd);
		}
		msleep(50);
	}
	return -1;
}

static int has_ff(int fd, int bit)
{
	unsigned char bits[FF_MAX / 8 + 1] = { 0 };

	ioctl(fd, EVIOCGBIT(EV_FF, sizeof(bits)), bits);
	return bits[bit / 8] >> (bit % 8) & 1;
}

/* Returns the effect id, which the kernel stores in the effect */
static int upload(int fd, struct ff_effect *effect)
{
	if (ioctl(fd, EVIOCSFF, effect) < 0)
		check(0, "upload effect type %#x: %s", effect->type, strerror(errno));
	return effect->id;
}

static void ff_write(int fd, int code, int value)
{
	struct input_event ev = { .type = EV_FF, .code = code, .value = value };

	if (write(fd, &ev, sizeof(ev)) != sizeof(ev))
		check(0, "write FF event: %s", strerror(errno));
}

static struct ff_effect constant(int level, int length)
{
	struct ff_effect e = { .type = FF_CONSTANT, .id = -1, .direction = 0x4000 };

	e.u.constant.level = level;
	e.replay.length = length;
	return e;
}

static int mark(void)
{
	int n;

	pthread_mutex_lock(&lock);
	n = sent_count;
	pthread_mutex_unlock(&lock);
	return n;
}

/* Last value of the direct force report, or -1 */
static int last_force(void)
{
	int i, value = -1;

	pthread_mutex_lock(&lock);
	for (i = sent_count - 1; i >= 0; i--)
		if (sent[i].data[0] == 0x40) {
			value = sent[i].data[1];
			break;
		}
	pthread_mutex_unlock(&lock);
	return value;
}

static int count_reports(int from, int id)
{
	int i, n = 0;

	pthread_mutex_lock(&lock);
	for (i = from; i < sent_count; i++)
		n += sent[i].data[0] == id;
	pthread_mutex_unlock(&lock);
	return n;
}

static void check_report(int index, const char *want, int len, const char *what)
{
	struct sent s = { 0 };
	char got[32] = "none";
	int i;

	pthread_mutex_lock(&lock);
	if (index < sent_count)
		s = sent[index];
	pthread_mutex_unlock(&lock);
	for (i = 0; i < s.len; i++)
		sprintf(got + 3 * i, "%02x ", s.data[i]);
	check(s.len == len && !memcmp(s.data, want, len), "%s (%s)", what, got);
}

/* ---- scenarios ---- */

static void test_main(void)
{
	struct ff_effect e;
	struct input_absinfo abs;
	int fd, id, sine, from, i, low, high, value;
	long start, stopped;
	unsigned char keys[KEY_MAX / 8 + 1] = { 0 };

	check(!load_module("hid-tmff", "t100_max_force=60 t100_min_force=0"), "load module");
	plug();
	fd = open_wheel();
	check(fd >= 0, "wheel appears as input device");
	check(has_ff(fd, FF_CONSTANT) && has_ff(fd, FF_PERIODIC) && has_ff(fd, FF_SPRING) &&
	      has_ff(fd, FF_GAIN) && !has_ff(fd, FF_DAMPER), "offers constant, periodic, spring, gain");

	for (i = 0; i < 3; i++)
		send_input(-300, 200, 50, 0x10001);
	msleep(100);
	ioctl(fd, EVIOCGABS(ABS_X), &abs);
	value = abs.value;
	ioctl(fd, EVIOCGABS(ABS_Y), &abs);
	i = abs.value;
	ioctl(fd, EVIOCGABS(ABS_RZ), &abs);
	check(value == 212 && i == 200 && abs.value == 50, "axes: X=%d Y=%d RZ=%d", value, i, abs.value);
	for (i = -512; i <= 511; i += 341) {
		send_input(i, 255, 255, 0x10001);
		send_input(i, 255, 255, 0x10001);
		msleep(60);
		ioctl(fd, EVIOCGABS(ABS_X), &abs);
		check(abs.value == i + 512 && abs.minimum == 0 && abs.maximum == 1023,
		      "steering %d is reported as %d of %d to %d", i, abs.value, abs.minimum, abs.maximum);
	}
	ioctl(fd, EVIOCGKEY(sizeof(keys)), keys);
	check(keys[BTN_JOYSTICK / 8] >> (BTN_JOYSTICK % 8) & 1 &&
	      keys[BTN_TRIGGER_HAPPY1 / 8] >> (BTN_TRIGGER_HAPPY1 % 8) & 1, "buttons 1 and 17");

	from = mark();
	e = constant(0x4000, 0);
	id = upload(fd, &e);
	msleep(60);
	check(mark() == from, "nothing is sent before an effect is played");
	ff_write(fd, id, 1);
	msleep(60);
	check_report(from, "\x40\xa6\x80\x00\x00", 5, "constant force, limited to 60%");
	check(count_reports(from, 0x40) == 1, "steady force is sent only once");

	write_file("/sys/module/hid_tmff/parameters/t100_max_force", "100");
	msleep(60);
	check(last_force() == 0xc0, "limit can be changed while playing (%#x)", last_force());
	e.u.constant.level = 0x7fff;
	upload(fd, &e);
	msleep(60);
	check(last_force() == 0xff, "full force one way (%#x)", last_force());
	e.u.constant.level = -0x7fff;
	upload(fd, &e);
	msleep(60);
	check(last_force() == 0x01, "full force other way (%#x)", last_force());
	ff_write(fd, FF_GAIN, 0x8000);
	msleep(60);
	check(last_force() == 0x41, "half gain (%#x)", last_force());
	ff_write(fd, FF_GAIN, 0xffff);
	e.direction = 0xc000;
	upload(fd, &e);
	msleep(60);
	check(last_force() == 0xff, "direction flips force (%#x)", last_force());
	ff_write(fd, id, 0);
	msleep(60);
	check(last_force() == 0x80, "stop releases the wheel (%#x)", last_force());

	from = mark();
	e = constant(0x7fff, 150);
	id = upload(fd, &e);
	start = now_ms();
	ff_write(fd, id, 1);
	msleep(400);
	stopped = sent[mark() - 1].ms - start;
	check(last_force() == 0x80 && stopped >= 140 && stopped <= 190, "timed effect ends by itself after %ld ms", stopped);

	memset(&e, 0, sizeof(e));
	e.type = FF_PERIODIC;
	e.id = -1;
	e.direction = 0x4000;
	e.u.periodic.waveform = FF_SINE;
	e.u.periodic.period = 200;
	e.u.periodic.magnitude = 0x4000;
	sine = upload(fd, &e);
	from = mark();
	ff_write(fd, sine, 1);
	msleep(1000);
	low = 255; high = 0; i = from;
	int crossings = 0, previous = 0x80;
	for (; i < mark(); i++) {
		value = sent[i].data[1];
		low = value < low ? value : low;
		high = value > high ? value : high;
		if (previous < 0x80 && value >= 0x80)
			crossings++;
		previous = value;
	}
	check(low >= 0x40 && low <= 0x44 && high >= 0xbc && high <= 0xc0, "sine swings %#x to %#x", low, high);
	check(crossings >= 4 && crossings <= 5, "sine has the right period (%d waves in 1 s)", crossings);

	/* City Car Driving asks for vibrations of 0 and 10 ms */
	for (i = 0; i <= 10; i += 10) {
		int j;

		e.u.periodic.period = i;
		e.id = sine;
		upload(fd, &e);
		msleep(60);
		from = mark();
		msleep(1000);
		crossings = 0;
		previous = 0x80;
		for (j = from; j < mark(); j++) {
			value = sent[j].data[1];
			if (previous < 0x80 && value >= 0x80)
				crossings++;
			previous = value;
		}
		check(crossings >= 20 && crossings <= 33, "%d ms vibration is slowed down (%d waves in 1 s)", i, crossings);
	}
	e.u.periodic.period = 200;

	for (i = 0; i < 3; i++) {
		struct ff_effect many = constant(0x7fff, 0);

		ff_write(fd, upload(fd, &many), 1);
	}
	msleep(60);
	check(last_force() == 0xff, "several effects add up without overflow (%#x)", last_force());
	close(fd);
	msleep(60);
	check(last_force() == 0x80, "closing the game releases the wheel (%#x)", last_force());

	/* Slow wheel: requests must not pile up */
	fd = open_wheel();
	e.id = -1;
	reply_delay_ms = 40;
	sine = upload(fd, &e);
	ff_write(fd, sine, 1);
	msleep(1000);
	from = mark();
	start = now_ms();
	ff_write(fd, sine, 0);
	msleep(400);
	stopped = sent[mark() - 1].ms - start;
	check(last_force() == 0x80 && stopped <= 130, "slow wheel still stops within %ld ms", stopped);
	reply_delay_ms = 0;

	/* Unplug while playing, with the device still open */
	e = constant(0x7fff, 0);
	id = upload(fd, &e);
	ff_write(fd, id, 1);
	msleep(60);
	unplug();
	msleep(300);
	close(fd);
	plug();
	fd = open_wheel();
	check(fd >= 0, "wheel comes back after unplugging during an effect");
	e.id = -1;
	id = upload(fd, &e);
	ff_write(fd, id, 1);
	msleep(60);
	check(last_force() == 0xff, "force works after replugging (%#x)", last_force());

	/* Unload the module while playing */
	close(open_wheel());
	check(last_force() == 0xff, "a second program closing does not stop the effect");
	i = syscall(SYS_delete_module, "hid_tmff", O_NONBLOCK);
	msleep(200);
	check(!i && last_force() == 0x80, "unloading the module releases the wheel (%#x)", last_force());
	close(fd);
}

/* The default settings: weak forces are raised above the friction of the wheel */
static void test_friction(void)
{
	static const struct { int level, sent; } cases[] = {
		{ 64, 0x82 }, { -64, 0x7e }, { 0x4000, 0xbc }, { -0x4000, 0x44 },
		{ 0x7fff, 0xe6 }, { -0x7fff, 0x1a }, { 0, 0x80 },
	};
	struct ff_effect e = constant(0, 0);
	int fd, i, last = 0, steps = 0;

	check(!load_module("hid-tmff", ""), "load module with default settings");
	plug();
	fd = open_wheel();
	e.id = upload(fd, &e);
	ff_write(fd, e.id, 1);
	for (i = 0; i < (int)(sizeof(cases) / sizeof(cases[0])); i++) {
		e.u.constant.level = cases[i].level;
		upload(fd, &e);
		msleep(60);
		check(abs(last_force() - cases[i].sent) <= 1, "level %d sends %#x (expected %#x)",
		      cases[i].level, last_force(), cases[i].sent);
	}
	for (i = 0; i <= 0x7fff; i += 200) {
		e.u.constant.level = i;
		upload(fd, &e);
		msleep(20);
		steps += last_force() < last;
		last = last_force();
	}
	check(!steps, "a rising level never lowers the force");

	write_file("/sys/module/hid_tmff/parameters/t100_max_force", "10");
	msleep(60);
	check(last_force() == 0x8c, "the limit also holds for the added force (%#x)", last_force());
	close(fd);
	msleep(60);
	check(last_force() == 0x80, "closing the game releases the wheel (%#x)", last_force());
}

static struct ff_effect spring(int coeff, int saturation)
{
	struct ff_effect e = { .type = FF_SPRING, .id = -1 };

	e.u.condition[0].right_coeff = e.u.condition[0].left_coeff = coeff;
	e.u.condition[0].right_saturation = e.u.condition[0].left_saturation = saturation;
	return e;
}

static void test_spring(void)
{
	struct ff_effect e = spring(0x7fff, 0xffff), force = constant(0x4000, 0);
	int fd, id, from, reads;

	check(!load_module("hid-tmff", "t100_max_force=100 t100_min_force=0"), "load module");
	plug();
	fd = open_wheel();
	id = upload(fd, &e);
	from = mark();
	ff_write(fd, id, 1);
	msleep(100);
	check_report(from, "\x85\x02", 2, "spring slot requested");
	check(block_load_reads == 1, "slot number read back");
	check_report(from + 1, "\x43\x02\x00\x7f\x7f\x7f\x7f\x00", 8, "spring condition");
	check_report(from + 2, "\x41\x02\x7f", 3, "spring duration");
	check_report(from + 3, "\x4a\x02\x01", 3, "spring started");

	from = mark();
	e.u.condition[0].right_coeff = 0x4000;
	e.u.condition[0].center = -0x2000;
	upload(fd, &e);
	msleep(100);
	check_report(from, "\x43\x02\xe0\x40\x7f\x7f\x7f\x00", 8, "spring update");
	check(mark() == from + 1, "update does not restart the spring");
	msleep(4200);
	check_report(from + 3, "\x4a\x02\x01", 3, "spring is renewed before the wheel times out");
	from = mark();
	ff_write(fd, id, 0);
	msleep(100);
	check_report(from, "\x4a\x02\x03", 3, "spring stopped");
	from = mark();
	ff_write(fd, id, 1);
	msleep(100);
	close(fd);
	msleep(100);
	check_report(mark() - 1, "\x4a\x02\x03", 3, "closing the game stops the spring");
	check(count_reports(from, 0x85) == 0, "slot is reused");
	unplug();
	msleep(300);

	/* A wheel that refuses the spring must keep its other effects */
	stall_block_load = 1;
	plug();
	fd = open_wheel();
	reads = block_load_reads;
	e = spring(0x7fff, 0xffff);
	id = upload(fd, &e);
	ff_write(fd, id, 1);
	ff_write(fd, upload(fd, &force), 1);
	msleep(500);
	check(block_load_reads == reads + 1, "refused spring is tried once");
	check(last_force() == 0xc0, "constant force works without the spring (%#x)", last_force());
	close(fd);
}

/* Compare with the driver that ships with the kernel */
static void play_levels(int *result, int count, const int *levels)
{
	struct ff_effect e = constant(0, 0);
	int fd = open_wheel(), i, id;

	id = upload(fd, &e);
	ff_write(fd, id, 1);
	for (i = 0; i < count; i++) {
		e.u.constant.level = levels[i];
		upload(fd, &e);
		msleep(60);
		result[i] = last_force();
	}
	close(fd);
	msleep(60);
}

static void test_stock(void)
{
	static const int levels[] = { 0x7fff, 0x6000, 0x1234, 0x100, -0x100, -0x1234, -0x6000, -0x7fff };
	int n = sizeof(levels) / sizeof(*levels), i, first, same = 1, close_enough = 1;
	int stock[8], off[8], extended[8];
	struct sent original, ours;
	struct input_absinfo x;
	int fd;

	check(!load_module("stock-hid-tmff", ""), "load the kernel's own module");
	plug();
	first = mark();
	play_levels(stock, n, levels);
	original = sent[first + 1];
	unplug();
	syscall(SYS_delete_module, "hid_tmff", O_NONBLOCK);
	msleep(300);

	check(!load_module("hid-tmff", "t100_ff=N t100_unsigned_steering=N"), "load our module with t100_ff=N");
	plug();
	fd = open_wheel();
	send_input(-300, 255, 255, 0);
	send_input(-300, 255, 255, 0);
	msleep(60);
	ioctl(fd, EVIOCGABS(ABS_X), &x);
	check(x.value == -300 && x.minimum == -512 && x.maximum == 511, "steering can stay signed (%d)", x.value);
	close(fd);
	play_levels(off, n, levels);
	unplug();
	syscall(SYS_delete_module, "hid_tmff", O_NONBLOCK);
	msleep(300);

	check(!load_module("hid-tmff", "t100_max_force=100 t100_min_force=0"), "load our module with extended force feedback");
	plug();
	first = mark();
	play_levels(extended, n, levels);
	ours = sent[first];
	for (i = 0; i < n; i++) {
		printf("  level %6d: kernel %3d, t100_ff=N %3d, extended %3d\n", levels[i], stock[i], off[i], extended[i]);
		same &= stock[i] == off[i];
		close_enough &= abs(stock[i] - extended[i]) <= 1;
	}
	check(same, "t100_ff=N behaves exactly like the kernel's module");
	check(close_enough, "extended mode sends the same forces (within one step)");
	check(original.len == ours.len && original.data[0] == ours.data[0] &&
	      !memcmp(original.data + 2, ours.data + 2, original.len - 2), "report layout is identical");
}

int main(void)
{
	static const char *const modules[] = { MODULES };
	char cmdline[4096] = { 0 };
	unsigned int i;
	int fd;

	setvbuf(stdout, NULL, _IONBF, 0);
	mkdir("/proc", 0755);
	mkdir("/sys", 0755);
	mkdir("/dev", 0755);
	mount("proc", "/proc", "proc", 0, NULL);
	mount("sysfs", "/sys", "sysfs", 0, NULL);
	mount("devtmpfs", "/dev", "devtmpfs", 0, NULL);
	fd = open("/dev/console", O_RDWR);
	dup2(fd, 1);
	dup2(fd, 2);
	/* No SA_RESTART: the signal has to interrupt a blocking ioctl */
	sigaction(SIGUSR1, &(struct sigaction){ .sa_handler = ignore_signal }, NULL);

	fd = open("/rdesc.bin", O_RDONLY);
	rdesc_len = read(fd, rdesc, sizeof(rdesc));
	close(fd);
	for (i = 0; i < sizeof(modules) / sizeof(*modules); i++)
		if (load_module(modules[i], "") && errno != EEXIST)
			check(0, "load %s: %s", modules[i], strerror(errno));

	fd = open("/proc/cmdline", O_RDONLY);
	if (read(fd, cmdline, sizeof(cmdline) - 1) < 0)
		cmdline[0] = 0;
	if (strstr(cmdline, "t100test=friction"))
		test_friction();
	else if (strstr(cmdline, "t100test=spring"))
		test_spring();
	else if (strstr(cmdline, "t100test=stock"))
		test_stock();
	else
		test_main();

	printf("RESULT: %d checks, %d failed\n", checks, failures);
	sync();
	reboot(RB_POWER_OFF);
	return 0;
}
