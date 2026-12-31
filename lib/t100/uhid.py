"""Creates a virtual USB HID wheel through /dev/uhid."""
import os
import select
import struct

from . import evdev, pid

PATH = "/dev/uhid"
DESTROY, STOP, CLOSE, OUTPUT = 1, 3, 5, 6
GET_REPORT, GET_REPORT_REPLY, CREATE, INPUT, SET_REPORT, SET_REPORT_REPLY = 9, 10, 11, 12, 13, 14
EVENT_SIZE = 4380
EIO = 5
BUS_USB = 3

INPUT_REPORT = 1
AXIS_MAX = 0xFFFF
AXES = (0x10030, 0x10031, 0x10032)  # X, Y, Z
HAT = {(0, -1): 1, (1, -1): 2, (1, 0): 3, (1, 1): 4, (0, 1): 5, (-1, 1): 6, (-1, 0): 7, (-1, -1): 8}


def descriptor(button_count, force_types):
    """Axes, D-pad and buttons in the order Proton uses for its own devices, then force feedback."""
    padding = -button_count % 8
    return pid.page(1) + pid.usage(4) + pid.group(
        pid.APPLICATION,
        pid.usage(1), pid.group(
            pid.PHYSICAL, pid.report_id(INPUT_REPORT),
            *(pid.page(1) + pid.group(pid.PHYSICAL, pid.usage(axis & 0xFF), pid.logical(0, AXIS_MAX),
                                      pid.fields(32, 1), pid.data_in()) for axis in AXES),
            pid.page(1), pid.usage(0x39), pid.logical(1, 8), pid.fields(4, 1), pid.data_in(0x42),
            pid.fields(1, 4), pid.data_in(3),
            pid.page(9), b"\x19\x01", b"\x29" + bytes([button_count]), pid.logical(0, 1),
            pid.fields(1, button_count), pid.data_in(),
            pid.fields(1, padding) + pid.data_in(3) if padding else b""),
        pid.descriptor(force_types, AXES[:2], button_count) if force_types else b"")


def input_report(axes, hat, buttons, button_count):
    """axes are three values from 0 to AXIS_MAX, hat is (x, y), buttons a set of numbers from 1."""
    bits = sum(1 << number - 1 for number in buttons)
    return (struct.pack("<B3IB", INPUT_REPORT, *axes, HAT.get(tuple(hat), 0)) +
            bits.to_bytes((button_count + 7) // 8, "little"))


class Device:
    def __init__(self, name, product, report_descriptor, phys=b"thrustmaster-t100/bridge"):
        self.fd = os.open(PATH, os.O_RDWR | os.O_NONBLOCK)
        request = struct.pack("<I128s64s64sHHIIII", CREATE, name, phys, b"", len(report_descriptor),
                              BUS_USB, evdev.VENDOR, product, 0x0110, 0)
        try:
            os.write(self.fd, request + report_descriptor)
        except OSError:
            os.close(self.fd)
            raise

    def close(self):
        os.write(self.fd, struct.pack("<I", DESTROY))
        os.close(self.fd)

    def send(self, report):
        os.write(self.fd, struct.pack("<IH", INPUT, len(report)) + report)

    def receive(self, timeout=0):
        """Return the next message of a program: a report, "closed" when nobody listens anymore, or None."""
        if not select.select([self.fd], [], [], timeout)[0]:
            return None
        event = os.read(self.fd, EVENT_SIZE)
        kind = struct.unpack_from("<I", event)[0]
        if kind == OUTPUT:
            size = struct.unpack_from("<H", event, 4 + 4096)[0]
            return event[4:4 + size]
        if kind == GET_REPORT:  # there is nothing to read, but the kernel waits for an answer
            os.write(self.fd, struct.pack("<I4sHH", GET_REPORT_REPLY, event[4:8], EIO, 0))
        elif kind == SET_REPORT:
            number, size = struct.unpack_from("<I2xH", event, 4)
            os.write(self.fd, struct.pack("<IIH", SET_REPORT_REPLY, number, 0))
            return event[12:12 + size]
        elif kind in (CLOSE, STOP):
            return "closed"
        return None
