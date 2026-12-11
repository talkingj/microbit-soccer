# =====================================================================
#  STEP 1 - IR sensor check. NO MOTORS: safe to run on the desk.
#  Checks each IR sensor works and is where the code thinks it is.
#
#  How to use:
#   1. Flash this, turn the ball on, put the robot flat on the table.
#   2. Watch the serial output (screen /dev/tty.usbmodem* 115200).
#   3. Hold the ball ~30 cm away, in front of each sensor in turn:
#        front        -> strongest 2, angle   0
#        front-right  -> strongest 1, angle  60
#        back-right   -> strongest 6, angle 120
#        back         -> strongest 5, angle 180
#        back-left    -> strongest 4, angle 240
#        front-left   -> strongest 3, angle 300
#      "dir" is the worked-out ball direction: 0 = ahead, + = right,
#      - = left (so front-left shows about -60, back shows about 180)
#   4. Write down which sensor number lights up at each spot.
#      If they don't match the list, fix IR_ANGLES below.
#   Also: with the ball OFF, every count should be ~0. A sensor that
#   counts with no ball is seeing sunlight/room light or is faulty.
# =====================================================================

SAMPLE_US = 2500

# IR_1..IR_6 -> P6 P7 P9 P10 P4 P5
IR_PINS = [DigitalPin.P6, DigitalPin.P7, DigitalPin.P9,
    DigitalPin.P10, DigitalPin.P4, DigitalPin.P5]
# angle each sensor faces: 0 = forward, clockwise from above
# as fitted: 2 front, then clockwise from above 1, 6, 5 (back), 4, 3
IR_ANGLES = [60, 0, 300, 240, 180, 120]

ir_cos: List[number] = []
ir_sin: List[number] = []
ir_counts = [0, 0, 0, 0, 0, 0]
ir_samples = 0
ir_strongest = 0
ir_dir = 0
ir_strength = 0

led.enable(False)        # display shares pins with the IR sensors
for n in range(6):
    pins.set_pull(IR_PINS[n], PinPullMode.PULL_UP)
    ir_cos.append(Math.cos(IR_ANGLES[n] * Math.PI / 180))
    ir_sin.append(Math.sin(IR_ANGLES[n] * Math.PI / 180))
serial.write_line("step 1: IR check")

def ir_update():
    global ir_samples, ir_strongest, ir_dir, ir_strength
    for i in range(6):
        ir_counts[i] = 0
    ir_samples = 0
    end = input.running_time_micros() + SAMPLE_US
    while input.running_time_micros() < end:
        for j in range(6):
            ir_counts[j] += 1 - pins.digital_read_pin(IR_PINS[j])
        ir_samples += 1
    # weighted vector sum -> direction, strongest sensor -> strength
    x = 0
    y = 0
    best = 0
    ir_strongest = 0
    for k in range(6):
        x += ir_counts[k] * ir_cos[k]
        y += ir_counts[k] * ir_sin[k]
        if ir_counts[k] > best:
            best = ir_counts[k]
            ir_strongest = k + 1
    ir_strength = Math.round(best * 100 / max(1, ir_samples))
    # 0 = straight ahead, positive = clockwise (right), -180..180
    ir_dir = Math.round(Math.atan2(y, x) * 180 / Math.PI)

def on_forever():
    t0 = input.running_time_micros()
    ir_update()
    t1 = input.running_time_micros()
    # one readable line, e.g.
    # s1:0% s2:0% s3:4% s4:41% s5:12% s6:0% | samples 68 | 2850 us, 42 us/sample | strongest 4 (240 deg) | dir -128 str 41%
    # strength % of each sensor, sensor 1 first
    line = ""
    for i in range(6):
        line = line + "s" + str(i + 1) + ":" + str(Math.round(ir_counts[i] * 100 / max(1, ir_samples))) + "% "
    line = line + "| samples " + str(ir_samples)
    line = line + " | " + str(t1 - t0) + " us, "
    line = line + str(Math.round((t1 - t0) / max(1, ir_samples))) + " us/sample"
    if ir_strongest > 0:
        line = line + " | strongest " + str(ir_strongest) + " (" + str(IR_ANGLES[ir_strongest - 1]) + " deg)"
        line = line + " | dir " + str(ir_dir) + " str " + str(ir_strength) + "%"
    else:
        line = line + " | no ball"
    serial.write_line(line)
    basic.pause(200)
basic.forever(on_forever)
