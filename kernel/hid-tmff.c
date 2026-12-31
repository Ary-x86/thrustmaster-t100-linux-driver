// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Force feedback support for various HID compliant devices by ThrustMaster,
 * with extended force feedback for the Thrustmaster T100 / F430 wheel.
 *
 * This is a drop-in replacement for the hid-tmff module of the Linux kernel.
 * Every device except 044f:b65a is handled exactly as in the original.
 *
 *  Modified to support ThrustMaster devices by Zinx Verituse
 *  on 2003-01-25 from the Logitech force feedback driver,
 *  which is by Johann Deneux.
 *
 *  Copyright (c) 2003 Zinx Verituse <zinx@epicsol.org>
 *  Copyright (c) 2002 Johann Deneux
 *  Copyright (c) 2026 Aryan Swami-Persaud (T100 extensions)
 */

#include <linux/fixp-arith.h>
#include <linux/hid.h>
#include <linux/input.h>
#include <linux/jiffies.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/workqueue.h>

#define USB_VENDOR_ID_THRUSTMASTER		0x044f
#define THRUSTMASTER_DEVICE_ID_2_IN_1_DT	0xb320
#define THRUSTMASTER_DEVICE_ID_T100		0xb65a

/* Usages for thrustmaster devices I know about */
#define THRUSTMASTER_USAGE_FF	(HID_UP_GENDESK | 0xbb)

static bool t100_ff = true;
module_param(t100_ff, bool, 0444);
MODULE_PARM_DESC(t100_ff, "Use the extended T100 force feedback (default: Y). N restores stock behaviour.");

static bool t100_hw_spring = true;
module_param(t100_hw_spring, bool, 0444);
MODULE_PARM_DESC(t100_hw_spring, "Offer the T100's built-in spring effect (default: Y)");

static bool t100_unsigned_steering = true;
module_param(t100_unsigned_steering, bool, 0444);
MODULE_PARM_DESC(t100_unsigned_steering, "Report steering as 0 to 1023 instead of -512 to 511 (default: Y)");

static unsigned int t100_max_force = 80;
module_param(t100_max_force, uint, 0644);
MODULE_PARM_DESC(t100_max_force, "Force sent when a game asks for full force, in percent (default: 80)");

static unsigned int t100_min_force = 15;
module_param(t100_min_force, uint, 0644);
MODULE_PARM_DESC(t100_min_force, "Force added to overcome the friction of the wheel, in percent (default: 15)");

static unsigned int t100_update_ms = 8;
module_param(t100_update_ms, uint, 0644);
MODULE_PARM_DESC(t100_update_ms, "How often T100 forces are recalculated, in ms (default: 8)");

static const signed short ff_rumble[] = {
	FF_RUMBLE,
	-1
};

static const signed short ff_joystick[] = {
	FF_CONSTANT,
	-1
};

struct tmff_device {
	struct hid_report *report;
	struct hid_field *ff_field;
};

/* Changes values from 0 to 0xffff into values from minimum to maximum */
static inline int tmff_scale_u16(unsigned int in, int minimum, int maximum)
{
	s64 ret;

	ret = div_s64((s64)in * ((s64)maximum - minimum), 0xffff) + minimum;
	if (ret < minimum)
		return minimum;
	if (ret > maximum)
		return maximum;
	return ret;
}

/* Changes values from -0x80 to 0x7f into values from minimum to maximum */
static inline int tmff_scale_s8(int in, int minimum, int maximum)
{
	s64 ret;

	ret = div_s64((s64)(in + 0x80) * ((s64)maximum - minimum), 0xff) + minimum;
	if (ret < minimum)
		return minimum;
	if (ret > maximum)
		return maximum;
	return ret;
}

static int tmff_play(struct input_dev *dev, void *data,
		struct ff_effect *effect)
{
	struct hid_device *hid = input_get_drvdata(dev);
	struct tmff_device *tmff = data;
	struct hid_field *ff_field = tmff->ff_field;
	int x, y;
	int left, right;	/* Rumbling */

	switch (effect->type) {
	case FF_CONSTANT:
		x = tmff_scale_s8(effect->u.ramp.start_level,
					ff_field->logical_minimum,
					ff_field->logical_maximum);
		y = tmff_scale_s8(effect->u.ramp.end_level,
					ff_field->logical_minimum,
					ff_field->logical_maximum);

		dbg_hid("(x, y)=(%04x, %04x)\n", x, y);
		ff_field->value[0] = x;
		ff_field->value[1] = y;
		hid_hw_request(hid, tmff->report, HID_REQ_SET_REPORT);
		break;

	case FF_RUMBLE:
		left = tmff_scale_u16(effect->u.rumble.weak_magnitude,
					ff_field->logical_minimum,
					ff_field->logical_maximum);
		right = tmff_scale_u16(effect->u.rumble.strong_magnitude,
					ff_field->logical_minimum,
					ff_field->logical_maximum);

		/* 2-in-1 strong motor is left */
		if (hid->product == THRUSTMASTER_DEVICE_ID_2_IN_1_DT)
			swap(left, right);

		dbg_hid("(left,right)=(%08x, %08x)\n", left, right);
		ff_field->value[0] = left;
		ff_field->value[1] = right;
		hid_hw_request(hid, tmff->report, HID_REQ_SET_REPORT);
		break;
	}
	return 0;
}

/*
 * Thrustmaster T100
 *
 * Constant and periodic effects are mixed here and sent as a single force
 * through the same output report the stock driver uses. Springs run inside the
 * wheel itself, using the reports it describes on the HID PID usage page.
 *
 * All USB traffic happens in one work item, so nothing here sleeps in atomic
 * context and requests cannot pile up when the wheel answers slowly.
 */

#define T100_FADE_IN		(0x7fff / 50)	/* 2 percent */
#define T100_MAX_EFFECTS	16
#define T100_REPORT_MAX		8
#define T100_SPRING_REFRESH	msecs_to_jiffies(4000)

/* HID PID report ids from the wheel's report descriptor */
#define T100_SET_EFFECT		0x41
#define T100_SET_CONDITION	0x43
#define T100_EFFECT_OPERATION	0x4a
#define T100_CREATE_EFFECT	0x85
#define T100_BLOCK_LOAD		0x86

#define T100_EFFECT_SPRING	2
#define T100_LOAD_SUCCESS	1
#define T100_BLOCK_COUNT	4
#define T100_DURATION_MAX	0x7f	/* 127 * 64 ms */
#define T100_OP_START		1
#define T100_OP_STOP		3

struct t100_effect {
	bool started;
	int loops;
	unsigned long started_at;	/* keeps the phase across updates */
	unsigned long play_at;
	unsigned long stop_at;
};

struct t100_spring {
	bool on;
	s8 center;
	s8 right_coeff;
	s8 left_coeff;
	u8 right_saturation;
	u8 left_saturation;
	u8 deadband;
};

struct t100_device {
	struct hid_device *hid;
	struct input_dev *input;
	struct hid_report *report;
	struct hid_field *ff_field;
	struct delayed_work work;

	/* Protected by input->event_lock */
	struct t100_effect effects[T100_MAX_EFFECTS];
	u16 gain;
	bool removed;

	/* Only used by the work item */
	u8 *buf;
	int level;
	struct t100_spring spring;
	u8 spring_block;
	bool spring_failed;
	unsigned long spring_refresh;
};

static int t100_send(struct t100_device *t100, unsigned char type, size_t len)
{
	int ret = hid_hw_raw_request(t100->hid, t100->buf[0], t100->buf, len,
				     type, HID_REQ_SET_REPORT);

	return ret < 0 ? ret : 0;
}

static int t100_send_level(struct t100_device *t100, int level)
{
	struct hid_field *field = t100->ff_field;
	int min = field->logical_minimum;
	int max = field->logical_maximum;

	memset(t100->buf, 0, T100_REPORT_MAX);
	t100->buf[0] = t100->report->id;
	t100->buf[1] = tmff_scale_s8(level, min, max);
	t100->buf[2] = tmff_scale_s8(0, min, max);
	return t100_send(t100, HID_OUTPUT_REPORT, 1 + field->report_count);
}

static int t100_spring_operation(struct t100_device *t100, u8 operation)
{
	t100->buf[0] = T100_EFFECT_OPERATION;
	t100->buf[1] = t100->spring_block;
	t100->buf[2] = operation;
	return t100_send(t100, HID_OUTPUT_REPORT, 3);
}

/* Ask the wheel for a spring effect slot */
static int t100_spring_allocate(struct t100_device *t100)
{
	int ret;

	t100->buf[0] = T100_CREATE_EFFECT;
	t100->buf[1] = T100_EFFECT_SPRING;
	ret = t100_send(t100, HID_FEATURE_REPORT, 2);
	if (ret)
		return ret;

	memset(t100->buf, 0, T100_REPORT_MAX);
	t100->buf[0] = T100_BLOCK_LOAD;
	ret = hid_hw_raw_request(t100->hid, T100_BLOCK_LOAD, t100->buf, 3,
				 HID_FEATURE_REPORT, HID_REQ_GET_REPORT);
	if (ret < 0)
		return ret;
	if (ret < 3 || t100->buf[2] != T100_LOAD_SUCCESS ||
	    !t100->buf[1] || t100->buf[1] > T100_BLOCK_COUNT)
		return -EPROTO;

	t100->spring_block = t100->buf[1];
	return 0;
}

static int t100_spring_apply(struct t100_device *t100,
			     const struct t100_spring *spring, bool start)
{
	u8 *buf = t100->buf;
	int ret;

	if (!t100->spring_block) {
		ret = t100_spring_allocate(t100);
		if (ret)
			return ret;
	}

	buf[0] = T100_SET_CONDITION;
	buf[1] = t100->spring_block;
	buf[2] = spring->center;
	buf[3] = spring->right_coeff;
	buf[4] = spring->left_coeff;
	buf[5] = spring->right_saturation;
	buf[6] = spring->left_saturation;
	buf[7] = spring->deadband;
	ret = t100_send(t100, HID_OUTPUT_REPORT, 8);
	if (ret || !start)
		return ret;

	buf[0] = T100_SET_EFFECT;
	buf[1] = t100->spring_block;
	buf[2] = T100_DURATION_MAX;
	ret = t100_send(t100, HID_OUTPUT_REPORT, 3);
	if (ret)
		return ret;

	return t100_spring_operation(t100, T100_OP_START);
}

static void t100_update_spring(struct t100_device *t100,
			       const struct t100_spring *want)
{
	bool start;
	int ret = 0;

	if (t100->spring_failed)
		return;

	/*
	 * The longest duration the wheel accepts is about 8 seconds, so a
	 * spring that stays on has to be started again before it runs out.
	 */
	start = want->on && (!t100->spring.on ||
			     time_after(jiffies, t100->spring_refresh));
	if (!start && !memcmp(want, &t100->spring, sizeof(*want)))
		return;

	if (want->on)
		ret = t100_spring_apply(t100, want, start);
	else if (t100->spring_block)
		ret = t100_spring_operation(t100, T100_OP_STOP);

	if (ret) {
		hid_warn(t100->hid, "built-in spring does not respond (%d), disabling it\n", ret);
		t100->spring_failed = true;
		return;
	}
	t100->spring = *want;
	if (start)
		t100->spring_refresh = jiffies + T100_SPRING_REFRESH;
}

/* Fade a level in and out, t is the time since the start in ms */
static int t100_envelope(const struct ff_envelope *envelope, int level,
			 int t, int length)
{
	int magnitude = abs(level);
	int edge;

	if (envelope->attack_length && t < envelope->attack_length) {
		edge = min_t(int, envelope->attack_level, 0x7fff);
		magnitude = edge + (magnitude - edge) * t / envelope->attack_length;
	} else if (envelope->fade_length && length &&
		   t > length - envelope->fade_length) {
		edge = min_t(int, envelope->fade_level, 0x7fff);
		magnitude = edge + (magnitude - edge) * max(length - t, 0) /
			    envelope->fade_length;
	}
	return level < 0 ? -magnitude : magnitude;
}

/* One period of a waveform, position is 0 to 0xffff, result is +-0x7fff */
static int t100_wave(u16 waveform, u16 position)
{
	switch (waveform) {
	case FF_SQUARE:
		return position < 0x8000 ? 0x7fff : -0x7fff;
	case FF_TRIANGLE:
		return position < 0x8000 ? 2 * position - 0x7fff :
					   0x7fff - 2 * (position - 0x8000);
	case FF_SAW_UP:
		return min(position - 0x7fff, 0x7fff);
	case FF_SAW_DOWN:
		return max(0x7fff - position, -0x7fff);
	default:
		return fixp_sin16(position * 360 >> 16);
	}
}

static int t100_effect_level(const struct ff_effect *effect,
			     const struct t100_effect *state, unsigned long now)
{
	const struct ff_periodic_effect *periodic = &effect->u.periodic;
	int t = jiffies_to_msecs(now - state->play_at);
	int length = effect->replay.length;
	int level;
	u32 period, phase;

	if (effect->type == FF_CONSTANT) {
		level = t100_envelope(&effect->u.constant.envelope,
				      effect->u.constant.level, t, length);
	} else {
		/* Games also ask for 0 or 10 ms, which is too fast to follow */
		period = max_t(u32, periodic->period,
			       4 * clamp(READ_ONCE(t100_update_ms), 2U, 100U));
		phase = jiffies_to_msecs(now - state->started_at) % period;
		phase = phase * 0x10000 / period + periodic->phase;
		level = t100_envelope(&periodic->envelope, periodic->magnitude,
				      t, length);
		level = level * t100_wave(periodic->waveform, phase) / 0x7fff +
			periodic->offset;
	}

	/* The wheel has one axis, so only the sideways part counts */
	level = clamp(level, -0x7fff, 0x7fff);
	return level * fixp_sin16(effect->direction * 360 >> 16) / 0x7fff;
}

/*
 * Translate the level a game asks for into the level to send. The gears need
 * roughly 20 to 28 percent before the wheel starts to turn, so weak forces would
 * be lost. Start at t100_min_force instead, faded in to stay quiet around zero.
 */
static int t100_shape(const struct t100_device *t100, int level)
{
	int max = min(READ_ONCE(t100_max_force), 100U) * 0x7fff / 100;
	int floor = min(READ_ONCE(t100_min_force), 100U) * 0x7fff / 100;
	int size;

	floor = min(floor, max);
	level = div_s64((s64)level * t100->gain, 0xffff);
	size = abs(level);
	if (size < T100_FADE_IN)
		size = size * (floor + T100_FADE_IN * (max - floor) / 0x7fff) / T100_FADE_IN;
	else
		size = floor + size * (max - floor) / 0x7fff;
	return level < 0 ? -size : size;
}

/* Scale a spring strength by the game's gain and the user's limit */
static int t100_scale(const struct t100_device *t100, int value)
{
	unsigned int limit = min(READ_ONCE(t100_max_force), 100U);

	return div_s64((s64)value * t100->gain * limit, 0xffff * 100);
}

static void t100_get_spring(const struct t100_device *t100,
			    const struct ff_condition_effect *condition,
			    struct t100_spring *spring)
{
	spring->on = true;
	spring->center = condition->center / 256;
	spring->right_coeff = t100_scale(t100, condition->right_coeff) / 256;
	spring->left_coeff = t100_scale(t100, condition->left_coeff) / 256;
	spring->right_saturation = t100_scale(t100, condition->right_saturation) / 512;
	spring->left_saturation = t100_scale(t100, condition->left_saturation) / 512;
	spring->deadband = condition->deadband / 512;
}

/*
 * Combine everything that plays now. Returns true while effects are started.
 * Called with input->event_lock held.
 */
static bool t100_mix(struct t100_device *t100, int *level,
		     struct t100_spring *spring)
{
	const struct ff_effect *effects = t100->input->ff->effects;
	unsigned long now = jiffies;
	bool busy = false;
	int sum = 0;
	int i;

	for (i = 0; i < T100_MAX_EFFECTS; i++) {
		struct t100_effect *state = &t100->effects[i];
		const struct ff_effect *effect = &effects[i];

		if (!state->started)
			continue;

		if (effect->replay.length && time_after_eq(now, state->stop_at)) {
			if (--state->loops <= 0) {
				state->started = false;
				continue;
			}
			state->started_at = now;
			state->play_at = now + msecs_to_jiffies(effect->replay.delay);
			state->stop_at = state->play_at +
					 msecs_to_jiffies(effect->replay.length);
		}

		busy = true;
		if (time_before(now, state->play_at))
			continue;

		if (effect->type == FF_SPRING)
			t100_get_spring(t100, &effect->u.condition[0], spring);
		else
			sum += t100_effect_level(effect, state, now);
	}

	sum = t100_shape(t100, clamp(sum, -0x7fff, 0x7fff));
	*level = clamp(sum / 256, -0x7f, 0x7f);
	return busy;
}

static void t100_work(struct work_struct *work)
{
	struct t100_device *t100 = container_of(to_delayed_work(work),
						struct t100_device, work);
	struct t100_spring spring;
	unsigned long flags;
	int level;
	bool busy;

	memset(&spring, 0, sizeof(spring));

	spin_lock_irqsave(&t100->input->event_lock, flags);
	busy = t100_mix(t100, &level, &spring);
	spin_unlock_irqrestore(&t100->input->event_lock, flags);

	if (level != t100->level) {
		int ret = t100_send_level(t100, level);

		if (!ret)
			t100->level = level;
		else
			/* Keep trying, a missed stop would leave the motor on */
			busy = true;
		if (ret && ret != -ENODEV)
			hid_warn_ratelimited(t100->hid, "cannot set force: %d\n", ret);
	}
	t100_update_spring(t100, &spring);

	spin_lock_irqsave(&t100->input->event_lock, flags);
	if (busy && !t100->removed)
		queue_delayed_work(system_highpri_wq, &t100->work,
				   msecs_to_jiffies(clamp(READ_ONCE(t100_update_ms), 2U, 100U)));
	spin_unlock_irqrestore(&t100->input->event_lock, flags);
}

/* Called with input->event_lock held */
static void t100_kick(struct t100_device *t100)
{
	if (!t100->removed)
		mod_delayed_work(system_highpri_wq, &t100->work, 0);
}

static int t100_upload(struct input_dev *dev, struct ff_effect *effect,
		       struct ff_effect *old)
{
	struct t100_device *t100 = dev->ff->private;
	struct t100_effect *state = &t100->effects[effect->id];

	/* The input core stores the new effect right after this returns */
	spin_lock_irq(&dev->event_lock);
	if (state->started) {
		state->play_at = jiffies + msecs_to_jiffies(effect->replay.delay);
		state->stop_at = state->play_at +
				 msecs_to_jiffies(effect->replay.length);
	}
	spin_unlock_irq(&dev->event_lock);
	return 0;
}

static int t100_playback(struct input_dev *dev, int effect_id, int value)
{
	struct t100_device *t100 = dev->ff->private;
	const struct ff_effect *effect = &dev->ff->effects[effect_id];
	struct t100_effect *state = &t100->effects[effect_id];

	state->started = value > 0;
	state->loops = value;
	state->started_at = jiffies;
	state->play_at = jiffies + msecs_to_jiffies(effect->replay.delay);
	state->stop_at = state->play_at + msecs_to_jiffies(effect->replay.length);
	t100_kick(t100);
	return 0;
}

static void t100_set_gain(struct input_dev *dev, u16 gain)
{
	struct t100_device *t100 = dev->ff->private;

	t100->gain = gain;
	t100_kick(t100);
}

static int t100_init(struct hid_device *hid, struct input_dev *input,
		     struct hid_report *report, struct hid_field *ff_field)
{
	static const unsigned short bits[] = {
		FF_CONSTANT, FF_PERIODIC, FF_SINE, FF_SQUARE, FF_TRIANGLE,
		FF_SAW_UP, FF_SAW_DOWN, FF_GAIN,
	};
	struct t100_device *t100;
	int error;
	int i;

	if (ff_field->report_count >= T100_REPORT_MAX)
		return -EINVAL;

	t100 = kzalloc(sizeof(*t100), GFP_KERNEL);
	if (!t100)
		return -ENOMEM;

	t100->buf = devm_kzalloc(&hid->dev, T100_REPORT_MAX, GFP_KERNEL);
	if (!t100->buf) {
		error = -ENOMEM;
		goto fail;
	}

	t100->hid = hid;
	t100->input = input;
	t100->report = report;
	t100->ff_field = ff_field;
	t100->gain = 0xffff;
	INIT_DELAYED_WORK(&t100->work, t100_work);

	bitmap_zero(input->ffbit, FF_CNT);
	for (i = 0; i < ARRAY_SIZE(bits); i++)
		set_bit(bits[i], input->ffbit);
	if (t100_hw_spring)
		set_bit(FF_SPRING, input->ffbit);

	error = input_ff_create(input, T100_MAX_EFFECTS);
	if (error)
		goto fail;

	/* The input core frees t100 together with the input device */
	input->ff->private = t100;
	input->ff->upload = t100_upload;
	input->ff->playback = t100_playback;
	input->ff->set_gain = t100_set_gain;
	hid_set_drvdata(hid, t100);

	hid_info(hid, "experimental T100 force feedback, limited to %u%%\n",
		 min(t100_max_force, 100U));
	return 0;

fail:
	kfree(t100);
	return error;
}

static void tm_remove(struct hid_device *hid)
{
	struct t100_device *t100 = hid_get_drvdata(hid);
	unsigned long flags;

	if (t100) {
		spin_lock_irqsave(&t100->input->event_lock, flags);
		t100->removed = true;
		spin_unlock_irqrestore(&t100->input->event_lock, flags);
		cancel_delayed_work_sync(&t100->work);

		/* Let go of the wheel if it is still there */
		if (t100->level)
			t100_send_level(t100, 0);
		if (t100->spring.on)
			t100_spring_operation(t100, T100_OP_STOP);
	}
	hid_hw_stop(hid);
}

static int tm_input_configured(struct hid_device *hid, struct hid_input *hidinput)
{
	struct tmff_device *tmff;
	struct hid_report *report;
	struct list_head *report_list;
	struct input_dev *input_dev = hidinput->input;
	const struct hid_device_id *id;
	const signed short *ff_bits;
	int error;
	int i;

	if (!list_is_first(&hidinput->list, &hid->inputs))
		return 0;

	id = hid_match_device(hid, hid->driver);
	if (!id)
		return -ENODEV;

	ff_bits = (void *)id->driver_data;

	tmff = kzalloc(sizeof(*tmff), GFP_KERNEL);
	if (!tmff)
		return -ENOMEM;

	/* Find the report to use */
	report_list = &hid->report_enum[HID_OUTPUT_REPORT].report_list;
	list_for_each_entry(report, report_list, list) {
		int fieldnum;

		for (fieldnum = 0; fieldnum < report->maxfield; ++fieldnum) {
			struct hid_field *field = report->field[fieldnum];

			if (field->maxusage <= 0)
				continue;

			switch (field->usage[0].hid) {
			case THRUSTMASTER_USAGE_FF:
				if (field->report_count < 2) {
					hid_warn(hid, "ignoring FF field with report_count < 2\n");
					continue;
				}

				if (field->logical_maximum ==
						field->logical_minimum) {
					hid_warn(hid, "ignoring FF field with logical_maximum == logical_minimum\n");
					continue;
				}

				if (tmff->report && tmff->report != report) {
					hid_warn(hid, "ignoring FF field in other report\n");
					continue;
				}

				if (tmff->ff_field && tmff->ff_field != field) {
					hid_warn(hid, "ignoring duplicate FF field\n");
					continue;
				}

				tmff->report = report;
				tmff->ff_field = field;

				for (i = 0; ff_bits[i] >= 0; i++)
					set_bit(ff_bits[i], input_dev->ffbit);

				break;

			default:
				/* The T100 lists its spring reports here */
				if (hid->product == THRUSTMASTER_DEVICE_ID_T100)
					continue;
				hid_warn(hid, "ignoring unknown output usage %08x\n",
					 field->usage[0].hid);
				continue;
			}
		}
	}

	if (!tmff->report) {
		hid_err(hid, "can't find FF field in output reports\n");
		error = -ENODEV;
		goto fail;
	}

	if (hid->product == THRUSTMASTER_DEVICE_ID_T100 && t100_ff) {
		error = t100_init(hid, input_dev, tmff->report, tmff->ff_field);
		kfree(tmff);
		return error;
	}

	error = input_ff_create_memless(input_dev, tmff, tmff_play);
	if (error)
		goto fail;

	hid_info(hid, "force feedback for ThrustMaster devices by Zinx Verituse <zinx@epicsol.org>\n");
	return 0;

fail:
	kfree(tmff);
	return error;
}

/*
 * The wheel reports steering as a signed number. Some Windows games run through
 * Wine or Proton (City Car Driving 2.0) ignore the negative half of an axis, so
 * they cannot steer left. Every other racing wheel counts from 0, do the same.
 */
#define T100_INPUT_REPORT	1
#define T100_STEERING_RANGE	92	/* Offset in the report descriptor */
#define T100_STEERING_MAX	1023

static const u8 *tm_report_fixup(struct hid_device *hid, u8 *rdesc, unsigned int *size)
{
	static const u8 old_range[] = {
		0x16, 0x00, 0xfe,	/* Logical Minimum (-512) */
		0x26, 0xff, 0x01,	/* Logical Maximum (511) */
	};
	static const u8 new_range[] = {
		0x16, 0x00, 0x00,	/* Logical Minimum (0) */
		0x26, 0xff, 0x03,	/* Logical Maximum (1023) */
	};

	if (hid->product == THRUSTMASTER_DEVICE_ID_T100 && t100_unsigned_steering &&
	    *size >= T100_STEERING_RANGE + sizeof(old_range) &&
	    !memcmp(rdesc + T100_STEERING_RANGE, old_range, sizeof(old_range)))
		memcpy(rdesc + T100_STEERING_RANGE, new_range, sizeof(new_range));
	return rdesc;
}

static int tm_raw_event(struct hid_device *hid, struct hid_report *report,
			u8 *data, int size)
{
	int i;

	if (hid->product != THRUSTMASTER_DEVICE_ID_T100 ||
	    report->type != HID_INPUT_REPORT || report->id != T100_INPUT_REPORT || size < 7)
		return 0;

	for (i = 0; i < report->maxfield; i++) {
		struct hid_field *field = report->field[i];

		/* Only if the descriptor was changed above */
		if (field->maxusage && field->usage[0].hid == HID_GD_X &&
		    field->logical_maximum == T100_STEERING_MAX)
			data[4] ^= 0x80;	/* Top bit of the 10 bit steering value */
	}
	return 0;
}

static const struct hid_device_id tm_devices[] = {
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb300),
		.driver_data = (unsigned long)ff_rumble },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb304),   /* FireStorm Dual Power 2 (and 3) */
		.driver_data = (unsigned long)ff_rumble },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, THRUSTMASTER_DEVICE_ID_2_IN_1_DT),   /* Dual Trigger 2-in-1 */
		.driver_data = (unsigned long)ff_rumble },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb323),   /* Dual Trigger 3-in-1 (PC Mode) */
		.driver_data = (unsigned long)ff_rumble },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb324),   /* Dual Trigger 3-in-1 (PS3 Mode) */
		.driver_data = (unsigned long)ff_rumble },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb605),   /* NASCAR PRO FF2 Wheel */
		.driver_data = (unsigned long)ff_joystick },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb651),	/* FGT Rumble Force Wheel */
		.driver_data = (unsigned long)ff_rumble },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb653),	/* RGT Force Feedback CLUTCH Raging Wheel */
		.driver_data = (unsigned long)ff_joystick },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, 0xb654),	/* FGT Force Feedback Wheel */
		.driver_data = (unsigned long)ff_joystick },
	{ HID_USB_DEVICE(USB_VENDOR_ID_THRUSTMASTER, THRUSTMASTER_DEVICE_ID_T100),	/* F430 / T100 */
		.driver_data = (unsigned long)ff_joystick },
	{ }
};
MODULE_DEVICE_TABLE(hid, tm_devices);

static struct hid_driver tm_driver = {
	.name = "thrustmaster",
	.id_table = tm_devices,
	.report_fixup = tm_report_fixup,
	.raw_event = tm_raw_event,
	.input_configured = tm_input_configured,
	.remove = tm_remove,
};
module_hid_driver(tm_driver);

MODULE_DESCRIPTION("Force feedback support for ThrustMaster devices, extended for the T100");
MODULE_LICENSE("GPL");
