# =====================================================================
#  RCJA Soccer robot - micro:bit V2 - MakeCode Python (all in one file)
#  Same movement as soccer_main.py, but with the ir-ball and tank
#  extension code built in, so no extension import is needed.
#  Written so it converts cleanly to Blocks:
#    - no classes, no bitwise operators
#    - every variable is global (that's how Blocks works)
#    - names are prefixed by what they belong to: heading_, chase_, ...
#  Drive: 2-wheel tank (differential) only
# =====================================================================

# =====================================================================
#  1. SETTINGS - the things you tune
# =====================================================================
# Motor pins are fixed by the PCB; just pick which connector is which side
# 0 = J3 (M1 A), 1 = J4 (M1 B), 2 = J5 (M2 A), 3 = J6 (M2 B)
LEFT_MOTOR = 0
RIGHT_MOTOR = 1
LEFT_REVERSED = False    # True if the left wheel spins backwards
RIGHT_REVERSED = False   # True if the right wheel spins backwards
PCF_ADDR = 56            # 0x38 = PCF8574A with A0-A2 to GND (plain PCF8574 = 32)

SAMPLE_US = 2500         # IR sampling window in us (~3 ball cycles)
NO_BALL = 5              # ball strength % below this = no ball seen
SPEED = 300              # drive speed 0..1023, start slow
STEER_GAIN = 8           # how hard to turn toward the ball
HEADING_HOLD = True      # use compass to face the start direction
TURN_GAIN = 4            # how hard to turn back to that heading
DEBUG = True             # send values to "Show data Device"
DEBUG_MS = 100           # how often to send debug values (ms)
TIMING = True            # True = send loop timings instead of IR values

# =====================================================================
#  2. FIXED BY THE PCB - don't change
# =====================================================================
# IR_1..IR_6 -> P6 P7 P9 P10 P4 P5 (J2 edge pads 33 32 26 25 35 34)
IR_PINS = [DigitalPin.P6, DigitalPin.P7, DigitalPin.P9,
    DigitalPin.P10, DigitalPin.P4, DigitalPin.P5]
# facing angle of each sensor as fitted on the robot: 0 = forward,
# clockwise seen from above. As fitted on the robot: sensor 2 forward,
# then clockwise 1, 6, 5 (straight back), 4, 3
IR_ANGLES = [60, 0, 300, 240, 180, 120]
# motor speed (PWM) pin for J3 J4 J5 J6
MOTOR_PWM = [AnalogPin.P2, AnalogPin.P8, AnalogPin.P0, AnalogPin.P1]
# PCF8574A bit values for IN1 / IN2 of J3 J4 J5 J6
MOTOR_IN1 = [64, 32, 4, 2]
MOTOR_IN2 = [128, 16, 8, 1]

# =====================================================================
#  3. WORKING VARIABLES - MakeCode needs globals created up front
# =====================================================================
ir_cos: List[number] = []
ir_sin: List[number] = []
ir_counts = [0, 0, 0, 0, 0, 0]
ir_samples = 0
ir_dir = 0
ir_strength = 0
motor_speeds = [0, 0, 0, 0]
motor_last_byte = -1             # last byte sent, so unchanged writes are skipped
heading_err = 0
heading_target = 0
chase_steer = 0
debug_next = 0
time_a = 0
time_b = 0
time_c = 0
time_last = 0
sum_ir = 0
sum_drive = 0
sum_period = 0
sum_samples = 0
sum_loops = 0

# =====================================================================
#  4. FUNCTIONS
# =====================================================================

# ---------------- IR ball (was the ir_ball extension) ----------------
def ir_setup():
    for i in range(6):
        pins.set_pull(IR_PINS[i], PinPullMode.PULL_UP)
        ir_cos.append(Math.cos(IR_ANGLES[i] * Math.PI / 180))
        ir_sin.append(Math.sin(IR_ANGLES[i] * Math.PI / 180))

def ir_update():
    # count how often each receiver sees IR during SAMPLE_US, then
    # weighted vector sum -> direction, strongest sensor -> strength
    global ir_samples, ir_dir, ir_strength
    for i in range(6):
        ir_counts[i] = 0
    ir_samples = 0
    end = input.running_time_micros() + SAMPLE_US
    while input.running_time_micros() < end:
        for j in range(6):
            # pin reads 0 when it sees IR, so 1 - read adds 1
            ir_counts[j] += 1 - pins.digital_read_pin(IR_PINS[j])
        ir_samples += 1
    x = 0
    y = 0
    best = 0
    for k in range(6):
        x += ir_counts[k] * ir_cos[k]
        y += ir_counts[k] * ir_sin[k]
        if ir_counts[k] > best:
            best = ir_counts[k]
    ir_strength = Math.round(best * 100 / max(1, ir_samples))
    # 0 = straight ahead, positive = clockwise, -180..180
    ir_dir = Math.atan2(y, x) * 180 / Math.PI

def ball_seen():
    return ir_strength >= NO_BALL

# ---------------- motors (was the tank extension) ----------------
def motor_setup():
    for i in range(4):
        pins.analog_write_pin(MOTOR_PWM[i], 0)
        pins.analog_set_period(MOTOR_PWM[i], 1000)   # 1 kHz instead of 50 Hz

def motor_apply():
    # one I2C byte for direction (only if it changed) and four PWM writes
    global motor_last_byte
    dir_byte = 0
    for i in range(4):
        s = motor_speeds[i]
        if (i == LEFT_MOTOR and LEFT_REVERSED) or (i == RIGHT_MOTOR and RIGHT_REVERSED):
            s = 0 - s
        if s > 0:
            dir_byte += MOTOR_IN1[i]
        elif s < 0:
            dir_byte += MOTOR_IN2[i]
        else:
            dir_byte += MOTOR_IN1[i] + MOTOR_IN2[i]  # both high = brake
    if dir_byte != motor_last_byte:
        pins.i2c_write_number(PCF_ADDR, dir_byte, NumberFormat.UINT8_LE, False)
        motor_last_byte = dir_byte
    for j in range(4):
        pins.analog_write_pin(MOTOR_PWM[j], min(1023, abs(Math.round(motor_speeds[j]))))

def drive(left: number, right: number):
    # -1023 (full reverse) .. 1023 (full forward), 0 = brake
    for i in range(4):
        motor_speeds[i] = 0
    motor_speeds[LEFT_MOTOR] = Math.constrain(left, -1023, 1023)
    motor_speeds[RIGHT_MOTOR] = Math.constrain(right, -1023, 1023)
    motor_apply()

def spin(speed: number):
    # positive = clockwise (right), negative = left
    drive(speed, 0 - speed)

def stop():
    for i in range(4):
        motor_speeds[i] = 0
    motor_apply()

# ---------------- compass ----------------
def heading_correction():
    global heading_err
    if not HEADING_HOLD:
        return 0
    heading_err = input.compass_heading() - heading_target
    while heading_err > 180:
        heading_err += -360
    while heading_err < -180:
        heading_err += 360
    return 0 - heading_err * TURN_GAIN

# ---------------- strategy ----------------
def chase_ball(turn: number):
    # tank drive can't strafe, so turn to face the ball
    global chase_steer
    if not ball_seen():
        spin(turn)                          # no ball: face start heading
    elif abs(ir_dir) > 90:
        if ir_dir > 0:                      # ball behind: spin toward it
            spin(SPEED)
        else:
            spin(0 - SPEED)
    else:
        chase_steer = ir_dir * STEER_GAIN   # drive at it, steering
        drive(SPEED + chase_steer, SPEED - chase_steer)

# ---------------- debug ----------------
def timing_add():
    # add this loop's stage times to the running totals
    global time_last, sum_ir, sum_drive, sum_period
    global sum_samples, sum_loops
    sum_ir += time_b - time_a
    sum_drive += time_c - time_b
    sum_samples += ir_samples
    if time_last > 0:
        sum_period += time_a - time_last    # start to start, includes everything
    time_last = time_a
    sum_loops += 1

def debug_log():
    # Serial output is slow (~1 ms per value), so only send every
    # DEBUG_MS milliseconds. Keeps the loop fast and the graphs readable.
    global debug_next, sum_ir, sum_drive, sum_period
    global sum_samples, sum_loops
    if DEBUG and input.running_time() >= debug_next:
        debug_next = input.running_time() + DEBUG_MS
        if TIMING:
            # averages over the last DEBUG_MS, in microseconds
            serial.write_value("ir_us", Math.round(sum_ir / sum_loops))
            serial.write_value("drive_us", Math.round(sum_drive / sum_loops))
            serial.write_value("loop_us", Math.round(sum_period / sum_loops))
            serial.write_value("samples", Math.round(sum_samples / sum_loops))
            serial.write_value("loops", sum_loops)
        else:
            serial.write_value("ir1", ir_counts[0])
            serial.write_value("ir2", ir_counts[1])
            serial.write_value("ir3", ir_counts[2])
            serial.write_value("ir4", ir_counts[3])
            serial.write_value("ir5", ir_counts[4])
            serial.write_value("ir6", ir_counts[5])
        sum_ir = 0
        sum_drive = 0
        sum_period = 0
        sum_samples = 0
        sum_loops = 0

# =====================================================================
#  5. HARDWARE SETUP - order matters: compass before display off
# =====================================================================
serial.write_line("boot")          # checkpoint 1
if HEADING_HOLD:
    # first compass read runs calibration - needs the display, so do it
    # before the display is turned off
    heading_target = input.compass_heading()
led.enable(False)        # P4 P6 P7 P9 P10 are LED pins, used by the IR sensors

ir_setup()
motor_setup()

serial.write_line("pins done")     # checkpoint: before first I2C write
stop()
serial.write_line("i2c done")      # checkpoint: after first I2C write
serial.write_line("setup done")    # checkpoint 2

# =====================================================================
#  6. MAIN LOOP
#     basic.forever pauses ~20 ms after each run. The "while True" inside
#     means on_forever never returns, so that pause never happens.
# =====================================================================
def on_forever():
    global time_a, time_b, time_c
    while True:
        time_a = input.running_time_micros()
        ir_update()                         # sample + work out ball angle
        time_b = input.running_time_micros()
        chase_ball(heading_correction())    # compass + motors
        time_c = input.running_time_micros()
        timing_add()
        debug_log()
basic.forever(on_forever)
