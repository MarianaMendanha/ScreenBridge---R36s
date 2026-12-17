"""Linux-only integration check for the uinput path (needs root + /dev/uinput).

Creates the virtual devices, injects events through InputManager and reads
them back from /dev/input/eventN exactly as an emulator would.
Run on the console or in a privileged Linux container:
    sudo python3 tests/linux_uinput_check.py
"""

import os
import select
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import config as config_mod  # noqa: E402
from screenbridge.input import uinput as ui  # noqa: E402
from screenbridge.input.manager import InputManager  # noqa: E402


def read_events(fd, timeout=0.5):
    out, end = [], time.time() + timeout
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            data = os.read(fd, 24 * 64)
            for off in range(0, len(data), ui.INPUT_EVENT.size):
                _, _, t, c, v = ui.INPUT_EVENT.unpack_from(data, off)
                out.append((t, c, v))
    return out


def ensure_nodes():
    """Containers have no udev: create missing /dev/input/eventN from sysfs."""
    os.makedirs("/dev/input", exist_ok=True)
    base = "/sys/class/input"
    for n in os.listdir(base):
        if n.startswith("event") and not os.path.exists(f"/dev/input/{n}"):
            with open(f"{base}/{n}/dev") as f:
                major, minor = (int(x) for x in f.read().split(":"))
            os.mknod(f"/dev/input/{n}", 0o600 | 0o020000, os.makedev(major, minor))


def main():
    ok, why = ui.uinput_available()
    if not ok:
        print("SKIP:", why)
        return 0
    cfg = config_mod.load(None, {"input": {"backend": "uinput", "devices": "touch,absmouse,mouse"},
                                 "capture": {"backend": "drm"}})
    mgr = InputManager(cfg)
    print("modes:", mgr.capabilities())
    time.sleep(0.5)  # let udev create the nodes
    ensure_nodes()
    devs = {d["name"]: d for d in ui.list_devices()}
    for name in ("ScreenBridge Touchscreen", "ScreenBridge Pointer", "ScreenBridge Mouse"):
        assert name in devs, f"{name} not found in /dev/input: {list(devs)}"
    touch = devs["ScreenBridge Touchscreen"]
    assert ui.BTN_TOUCH in touch["keys"] and ui.ABS_MT_POSITION_X in touch["abs"]
    assert touch["abs"][ui.ABS_X][2] == 639, touch["abs"][ui.ABS_X]

    fd = os.open(touch["path"], os.O_RDONLY | os.O_NONBLOCK)
    mgr.handle("c1", {"kind": "touch", "action": "down", "x": 0.5, "y": 0.25})
    mgr.handle("c1", {"kind": "touch", "action": "move", "x": 1.0, "y": 1.0})
    ev = read_events(fd)
    assert (ui.EV_KEY, ui.BTN_TOUCH, 1) in ev, ev
    assert (ui.EV_ABS, ui.ABS_X, 320) in ev and (ui.EV_ABS, ui.ABS_Y, 120) in ev, ev
    assert (ui.EV_ABS, ui.ABS_X, 639) in ev and (ui.EV_ABS, ui.ABS_Y, 479) in ev, ev
    mgr.release_client("c1")  # disconnect must lift the finger
    ev = read_events(fd)
    assert (ui.EV_KEY, ui.BTN_TOUCH, 0) in ev, ev
    os.close(fd)

    mfd = os.open(devs["ScreenBridge Mouse"]["path"], os.O_RDONLY | os.O_NONBLOCK)
    mgr.handle("c2", {"kind": "mouse", "dx": 0.1, "dy": -0.05})
    mgr.handle("c2", {"kind": "mouse", "action": "down", "button": 0})
    ev = read_events(mfd)
    assert (ui.EV_REL, ui.REL_X, 64) in ev and (ui.EV_REL, ui.REL_Y, -24) in ev, ev
    assert (ui.EV_KEY, ui.BTN_LEFT, 1) in ev, ev
    os.close(mfd)
    mgr.close()
    print("PASS: uinput touchscreen + mouse events verified through evdev")
    check_absmouse_default()
    check_merge()
    check_pad()
    check_menu_gamepad()
    check_learn()
    return 0


def check_absmouse_default():
    """Default devices (touch,absmouse): "Mouse absoluto" also moves a relative mouse."""
    cfg = config_mod.load(None, {"input": {"backend": "uinput"}, "capture": {"backend": "drm"}})
    mgr = InputManager(cfg)
    assert "mouse" not in mgr.capabilities()["modes"], mgr.capabilities()
    time.sleep(0.4)
    ensure_nodes()
    devs = {d["name"]: d for d in ui.list_devices()}
    rel, ab = devs["ScreenBridge Mouse"], devs["ScreenBridge Pointer"]
    rfd = os.open(rel["path"], os.O_RDONLY | os.O_NONBLOCK)
    afd = os.open(ab["path"], os.O_RDONLY | os.O_NONBLOCK)
    mgr.handle("c3", {"kind": "absmouse", "action": "down", "x": 0.5, "y": 0.25})
    mgr.handle("c3", {"kind": "absmouse", "action": "move", "x": 0.75, "y": 0.5})
    mgr.handle("c3", {"kind": "absmouse", "action": "up", "x": 0.75, "y": 0.5})
    rev, aev = read_events(rfd), read_events(afd)
    xs = [v for t, c, v in rev if t == ui.EV_REL and c == ui.REL_X]
    ys = [v for t, c, v in rev if t == ui.EV_REL and c == ui.REL_Y]
    # home to the corner, then +320/+120, then +160/+120 -> ends at (480, 240)
    assert xs[0] <= -640 and sum(xs[1:]) == 479 and ys[0] <= -480 and sum(ys[1:]) == 240, rev
    assert (ui.EV_KEY, ui.BTN_LEFT, 1) in rev and (ui.EV_KEY, ui.BTN_LEFT, 0) in rev, rev
    assert (ui.EV_ABS, ui.ABS_X, 479) in aev and (ui.EV_KEY, ui.BTN_LEFT, 1) in aev, aev
    os.close(rfd)
    os.close(afd)
    mgr.close()
    print("PASS: absolute mouse drives the pointer device and a relative mouse to the same spot")


def check_menu_gamepad():
    """The on-console menu must understand a typical RK3326 pad (D-pad buttons + stick)."""
    from screenbridge.console_ui import gamepad as gp
    axes = {c: (-1800, 1800, 16, 128) for c in (ui.ABS_X, ui.ABS_Y)}
    pad = ui.UInputDevice("Fake Menu Pad", keys=(gp.BTN_DPAD_UP, gp.BTN_DPAD_DOWN, gp.BTN_DPAD_LEFT,
                                                 gp.BTN_DPAD_RIGHT, ui.BTN_SOUTH, ui.BTN_EAST, ui.BTN_SELECT,
                                                 ui.BTN_START), abs_axes=axes)
    time.sleep(0.3)
    ensure_nodes()
    pads = gp.Gamepads()
    names = [d["name"] for d in pads.fds.values()]
    assert "Fake Menu Pad" in names, names

    def press(code, hold=0.0):
        pad.emit([(ui.EV_KEY, code, 1)])
        got = pads.poll(0.2)
        if hold:
            end = time.monotonic() + hold
            while time.monotonic() < end:
                got += pads.poll(0.02)
        pad.emit([(ui.EV_KEY, code, 0)])
        got += pads.poll(0.05)
        return got

    assert press(gp.BTN_DPAD_DOWN) == ["down"]
    assert press(ui.BTN_EAST) == ["ok"]
    assert press(ui.BTN_SOUTH) == ["back"]
    assert press(ui.BTN_SELECT) == ["quit"]
    held = press(gp.BTN_DPAD_UP, hold=0.8)  # auto-repeat after 0.4 s
    assert held[0] == "up" and 3 <= len(held) <= 6 and set(held) == {"up"}, held
    pad.emit([(ui.EV_ABS, ui.ABS_X, 1700)])
    assert pads.poll(0.2) == ["right"]
    pad.emit([(ui.EV_ABS, ui.ABS_X, 0)])
    assert pads.poll(0.1) == []
    pads.close()
    pad.close()
    print("PASS: console menu reads D-pad, A/B, Select, stick and auto-repeat via evdev")


def _node_of(name):
    for d in ui.list_devices():
        if d["name"] == name:
            return d["path"]
    raise AssertionError(f"{name} not found")


def check_merge():
    from screenbridge.input.merge import GamepadMerge
    # A fake "physical" pad shaped like the R36S joypad.
    axes = {c: (-1800, 1800, 16, 128) for c in (ui.ABS_X, ui.ABS_Y, ui.ABS_RX, ui.ABS_RY)}
    phys = ui.UInputDevice("Fake R36S Gamepad", keys=(ui.BTN_SOUTH, ui.BTN_EAST, ui.BTN_START, ui.BTN_THUMBL,
                                                      ui.BTN_THUMBR), abs_axes=axes, vendor=0x1234, product=0x5678)
    time.sleep(0.3)
    ensure_nodes()
    m = GamepadMerge("Fake R36S Gamepad", ("ABS_RX", "ABS_RY"), "BTN_THUMBR", 40)
    # a "game" that opened the pad before and after the stylus started
    before = os.open(f"/dev/input/{os.path.basename(_node_of('Fake R36S Gamepad'))}", os.O_RDONLY | os.O_NONBLOCK)
    m.start()
    time.sleep(0.2)
    ensure_nodes()
    same = [d for d in ui.list_devices() if d["name"] == "Fake R36S Gamepad"]
    assert len(same) == 1, f"no second pad may appear: {same}"
    cfd = os.open(same[0]["path"], os.O_RDONLY | os.O_NONBLOCK)
    # physical button + left stick still reach every reader (nothing is grabbed)
    phys.emit([(ui.EV_KEY, ui.BTN_SOUTH, 1), (ui.EV_ABS, ui.ABS_X, 900)])
    for fd in (before, cfd):
        ev = read_events(fd, 0.3)
        assert (ui.EV_KEY, ui.BTN_SOUTH, 1) in ev and (ui.EV_ABS, ui.ABS_X, 900) in ev, ev
    # remote motion drives the right stick; stylus = R3 (injected into the pad itself)
    for _ in range(5):
        m.stick_motion(0.01, 0.0)
        time.sleep(0.01)
    m.stylus(True)
    ev = read_events(cfd, 0.3)
    rx = [v for t, c, v in ev if t == ui.EV_ABS and c == ui.ABS_RX]
    assert rx and max(rx) > 300, ev
    assert (ui.EV_KEY, ui.BTN_THUMBR, 1) in ev, ev
    # after the remote stops, the stick returns to rest (0)
    m.stylus(False)
    ev = read_events(cfd, 0.4)
    rx += [v for t, c, v in ev if t == ui.EV_ABS and c == ui.ABS_RX]
    assert rx[-1] == 0, rx
    assert (ui.EV_KEY, ui.BTN_THUMBR, 0) in ev, ev
    # physical input still works after the stylus is closed
    m.close()
    phys.emit([(ui.EV_KEY, ui.BTN_EAST, 1)])
    assert (ui.EV_KEY, ui.BTN_EAST, 1) in read_events(cfd, 0.2)
    os.close(cfd)
    os.close(before)
    phys.close()
    print("PASS: stylus injects stick + R3 into the pad itself; physical buttons keep reaching the game")


def check_pad():
    """Remote controller (on-screen pad / keyboard / PC gamepad) presses the pad's own buttons."""
    from screenbridge.input.merge import PAD_BUTTONS, GamepadMerge
    axes = {c: (-1800, 1800, 16, 128) for c in (ui.ABS_X, ui.ABS_Y, ui.ABS_RX, ui.ABS_RY)}
    keys = (ui.BTN_SOUTH, ui.BTN_EAST, ui.BTN_NORTH, ui.BTN_WEST, ui.BTN_TL, ui.BTN_TR, ui.BTN_TL2, ui.BTN_TR2,
            ui.BTN_SELECT, ui.BTN_START, ui.BTN_MODE, ui.BTN_THUMBL, ui.BTN_THUMBR,
            ui.BTN_DPAD_UP, ui.BTN_DPAD_UP + 1, ui.BTN_DPAD_UP + 2, ui.BTN_DPAD_UP + 3)
    phys = ui.UInputDevice("Fake R36S Pad", keys=keys, abs_axes=axes, vendor=0x1234, product=0x5679)
    time.sleep(0.3)
    ensure_nodes()
    cfg = config_mod.load(None, {"input": {"backend": "uinput", "devices": "touch", "gamepad_merge": "true",
                                           "gamepad_device": "Fake R36S Pad", "stick_axes": "ABS_RX,ABS_RY",
                                           "stylus_button": "BTN_TR2"}, "capture": {"backend": "drm"}})
    # a previous run was killed while holding the right stick: fuzz wide open, value pushed
    import fcntl, struct
    pfd = os.open(_node_of("Fake R36S Pad"), os.O_RDWR)
    fcntl.ioctl(pfd, 0x40000000 | (24 << 16) | (ord("E") << 8) | (0xC0 + ui.ABS_RX), struct.pack("6i", 1800, -1800, 1800, 14404, 128, 0))
    mgr = InputManager(cfg)
    time.sleep(0.2)
    ensure_nodes()
    b = bytearray(24)
    fcntl.ioctl(pfd, 0x80000000 | (24 << 16) | (ord("E") << 8) | (0x40 + ui.ABS_RX), b)
    v = struct.unpack("6i", b)
    assert v[3] < 14404 and v[0] == 0, ("a stick left held must be repaired at start", v)
    os.close(pfd)
    assert "pad" in mgr.capabilities()["modes"], mgr.capabilities()
    game = os.open(_node_of("Fake R36S Pad"), os.O_RDONLY | os.O_NONBLOCK)
    for name, code in PAD_BUTTONS.items():
        mgr.handle("c1", {"t": "input", "kind": "pad", "button": name, "action": "down"})
        mgr.handle("c1", {"t": "input", "kind": "pad", "button": name, "action": "up"})
        ev = read_events(game, 0.15)
        assert (ui.EV_KEY, code, 1) in ev and (ui.EV_KEY, code, 0) in ev, (name, ev)
    mgr.handle("c1", {"t": "input", "kind": "pad", "stick": "left", "x": 1.0, "y": -0.5})
    ev = read_events(game, 0.15)
    assert (ui.EV_ABS, ui.ABS_X, 1800) in ev and (ui.EV_ABS, ui.ABS_Y, -900) in ev, ev
    # the pad's driver re-reports the physical stick (centre) every poll: while the
    # remote holds the stick those reports must not reach the game
    import fcntl, struct
    def absinfo(fd, axis):
        b = bytearray(24)
        fcntl.ioctl(fd, 0x80000000 | (24 << 16) | (ord("E") << 8) | (0x40 + axis), b)
        return struct.unpack("6i", b)
    for _ in range(5):
        phys.emit([(ui.EV_ABS, ui.ABS_X, 0), (ui.EV_ABS, ui.ABS_Y, 0)])
        time.sleep(0.01)
    ev = read_events(game, 0.15)
    assert not any(t == ui.EV_ABS and c in (ui.ABS_X, ui.ABS_Y) for t, c, v in ev), ev
    assert absinfo(game, ui.ABS_X)[0] == 1800, absinfo(game, ui.ABS_X)
    mgr.handle("c1", {"t": "input", "kind": "pad", "stick": "left", "x": -0.5, "y": 0.5})  # moving while held
    ev = read_events(game, 0.15)
    assert (ui.EV_ABS, ui.ABS_X, -900) in ev and (ui.EV_ABS, ui.ABS_Y, 900) in ev, ev
    mgr.handle("c1", {"t": "input", "kind": "pad", "stick": "left", "x": 0, "y": 0})       # let go
    ev = read_events(game, 0.15)
    assert (ui.EV_ABS, ui.ABS_X, 0) in ev, ev
    assert absinfo(game, ui.ABS_X)[3] == 16 and absinfo(game, ui.ABS_Y)[3] == 16, "filter must be put back"
    phys.emit([(ui.EV_ABS, ui.ABS_X, 1200)])                                              # the player again
    ev = read_events(game, 0.15)
    assert (ui.EV_ABS, ui.ABS_X, 1200) in ev, ev
    phys.emit([(ui.EV_ABS, ui.ABS_X, 0)])
    read_events(game, 0.1)
    mgr.handle("c1", {"t": "input", "kind": "pad", "stick": "left", "x": 1.0, "y": -0.5})
    read_events(game, 0.1)
    # a viewer that disconnects with a button held and the stick pushed lets go of both
    mgr.handle("c1", {"t": "input", "kind": "pad", "button": "a", "action": "down"})
    read_events(game, 0.1)
    mgr.release_client("c1")
    ev = read_events(game, 0.15)
    assert (ui.EV_KEY, ui.BTN_EAST, 0) in ev and (ui.EV_ABS, ui.ABS_X, 0) in ev and (ui.EV_ABS, ui.ABS_Y, 0) in ev, ev
    assert absinfo(game, ui.ABS_X)[3] == 16, "disconnect must put the filter back"
    # names that are not buttons are ignored
    mgr.handle("c1", {"t": "input", "kind": "pad", "button": "power", "action": "down"})
    assert read_events(game, 0.1) == [], "unknown button must send nothing"
    mgr.close()
    os.close(game)
    phys.close()
    # a pad whose d-pad is a hat (ABS_HAT0X/Y), like many USB pads
    axes[ui.ABS_HAT0X] = axes[ui.ABS_HAT0Y] = (-1, 1, 0, 0)
    phys = ui.UInputDevice("Fake Hat Pad", keys=(ui.BTN_SOUTH, ui.BTN_EAST, ui.BTN_START, ui.BTN_THUMBR),
                           abs_axes=axes, vendor=0x1234, product=0x567a)
    time.sleep(0.3)
    ensure_nodes()
    m = GamepadMerge("Fake Hat Pad", ("ABS_RX", "ABS_RY"), "BTN_THUMBR", 40)
    m.start()
    game = os.open(_node_of("Fake Hat Pad"), os.O_RDONLY | os.O_NONBLOCK)
    m.pad_button("up", True)
    m.pad_button("left", True)
    ev = read_events(game, 0.15)
    assert (ui.EV_ABS, ui.ABS_HAT0Y, -1) in ev and (ui.EV_ABS, ui.ABS_HAT0X, -1) in ev, ev
    m.close()
    ev = read_events(game, 0.15)
    assert (ui.EV_ABS, ui.ABS_HAT0X, 0) in ev and (ui.EV_ABS, ui.ABS_HAT0Y, 0) in ev, ev
    os.close(game)
    phys.close()
    print("PASS: remote controller presses every console button, holds the stick against the driver's own reports, lets go on disconnect; hat d-pad")


def check_learn():
    """'Detectar stylus' on real evdev, plain and while the stylus injector is running."""
    from screenbridge.input.learn import LearnSession
    from screenbridge.input.merge import GamepadMerge
    axes = {c: (-1800, 1800, 16, 128) for c in (ui.ABS_X, ui.ABS_Y, ui.ABS_RX, ui.ABS_RY)}
    phys = ui.UInputDevice("Fake Learn Pad", keys=(ui.BTN_SOUTH, ui.BTN_START, ui.BTN_TR2, ui.BTN_THUMBR),
                           abs_axes=axes)
    time.sleep(0.3)
    ensure_nodes()

    def run(label):
        sess = LearnSession(timeout=5).start()
        time.sleep(0.3)
        assert sess.status()["state"] == "stick", sess.status()
        phys.emit([(ui.EV_ABS, ui.ABS_RX, 1750)]); time.sleep(0.05)
        phys.emit([(ui.EV_ABS, ui.ABS_RX, 0)]); time.sleep(0.1)
        assert sess.status()["state"] == "button", (label, sess.status())
        phys.emit([(ui.EV_KEY, ui.BTN_TR2, 1)]); phys.emit([(ui.EV_KEY, ui.BTN_TR2, 0)])
        st = sess.wait(2)
        assert st["state"] == "done", (label, st)
        assert st["result"]["stick_axes"] == "ABS_RX,ABS_RY" and st["result"]["stylus_button"] == "BTN_TR2", st

    run("plain")
    m = GamepadMerge("auto", ["auto"], "auto", 40)  # automatic: right stick + R2 from the hardware
    m.start()
    time.sleep(0.3)
    ensure_nodes()
    assert (m.ax, m.ay, m.button) == (ui.ABS_RX, ui.ABS_RY, ui.BTN_TR2), (m.ax, m.ay, m.button)
    assert m.info["stylus"] == "Analógico direito + R2", m.info
    run("merged")
    m.close()
    phys.close()
    print("PASS: Detectar stylus finds right stick + R2 on evdev (also with the stylus running); auto picks R2")


if __name__ == "__main__":
    sys.exit(main())
