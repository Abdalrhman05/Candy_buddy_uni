"""Candy Buddy: supervised first integration on Raspberry Pi 5.

Hardware: L298N + two wheel motors, HC-SR04 (ECHO via voltage divider),
SG90 servo on separately regulated 5 V, USB camera. No IR/load-cell fitted.

Safety: NOT a certified autonomous collision-avoidance system. For initial tests,
raise wheels off ground, keep a physical battery disconnect accessible, and
have an adult/operator supervising. The ultrasonic sensor only sees in front.
"""
from collections import deque
from statistics import median
from threading import Event, Lock, Thread
from time import monotonic, monotonic_ns, sleep
import cv2
from gpiozero import AngularServo, Motor, InputDevice, OutputDevice
from gpiozero.pins.lgpio import LGPIOFactory

# ----- Match these to the Candy Buddy project wiring -----
LEFT_FWD, LEFT_BACK, LEFT_EN = 5, 6, 12
RIGHT_FWD, RIGHT_BACK, RIGHT_EN = 19, 26, 13
TRIG, ECHO, SERVO_PIN = 23, 24, 17

TARGET_CM = 50.0
TOLERANCE_CM = 5.0
OBSTACLE_STOP_CM = 25.0
SENSOR_MAX_CM = 200.0
SENSOR_FRESH_SEC = 0.75
MOTOR_SPEED = 0.45          # fraction of PWM maximum, tune on raised wheels
STEERING_DEADZONE = 0.15    # fraction of image width
OFFER_SECONDS = 10.0        # timer = offer complete, NOT confirmed candy taken
DONE_SECONDS = 2.0
POST_OFFER_COOLDOWN = 15.0  # no reliable identity unless optional library installed
SERVO_REST = 0
SERVO_OFFER = 35            # start conservatively; calibrate tray without load
USE_HEAD_ORIENTATION = True
FACE_FRAMES_TO_APPROACH = 3
GAZE_FRAMES_TO_HOLD = 5
FACE_LOST_GRACE_SEC = 0.4
CAMERA_INDEX = 0
SHOW_WINDOW = True          # False when using an SSH terminal with no display

try:
    import face_recognition  # optional 128-D identity embeddings; may not be installed
except ImportError:
    face_recognition = None


def read_once_cm(trigger, echo):
    """Software-timed HC-SR04 reading with bounded wait. Returns None on errors."""
    trigger.off()
    sleep(0.004)
    if echo.is_active:
        return None
    trigger.on()
    sleep(0.00002)
    trigger.off()
    deadline = monotonic_ns() + 35_000_000
    while not echo.is_active:
        if monotonic_ns() > deadline:
            return None
    start = monotonic_ns()
    deadline = monotonic_ns() + 35_000_000
    while echo.is_active:
        if monotonic_ns() > deadline:
            return None
    cm = (monotonic_ns() - start) / 1e9 * 34300 / 2
    return cm if 2 <= cm <= SENSOR_MAX_CM else None


class UltrasonicReader:
    def __init__(self, trigger, echo):
        self.trigger, self.echo = trigger, echo
        self.lock, self.stop_event = Lock(), Event()
        self.latest_cm, self.latest_at = None, 0.0
        self.thread = Thread(target=self._worker, daemon=True)
        self.thread.start()

    def _worker(self):
        readings = deque(maxlen=5)
        while not self.stop_event.is_set():
            try:
                result = read_once_cm(self.trigger, self.echo)
            except Exception:
                result = None
            with self.lock:
                if result is None:
                    readings.clear()
                    self.latest_cm, self.latest_at = None, 0.0
                else:
                    readings.append(result)
                    self.latest_cm = median(readings)
                    self.latest_at = monotonic()
            self.stop_event.wait(0.075)

    def get(self):
        with self.lock:
            if monotonic() - self.latest_at > SENSOR_FRESH_SEC:
                return None
            return self.latest_cm

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=1.0)


def face_embedding(frame, box):
    """Return a proper 128-D embedding, or None when dependency/detection fails."""
    if face_recognition is None:
        return None
    x, y, w, h = map(int, box)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    encodings = face_recognition.face_encodings(rgb, [(y, x+w, y+h, x)], num_jitters=1)
    return encodings[0] if encodings else None


def same_identity(a, b, tolerance=0.50):
    if face_recognition is None or a is None or b is None:
        return False
    return bool(face_recognition.compare_faces([a], b, tolerance=tolerance)[0])


def main():
    factory = LGPIOFactory()
    left = right = servo = trig = echo = cap = ultrasonic = None
    state = 'SEARCH'
    stopped = True
    last_command = 'STOP'
    last_loop = monotonic()
    try:
        left = Motor(forward=LEFT_FWD, backward=LEFT_BACK, enable=LEFT_EN,
                     pwm=True, pin_factory=factory)
        right = Motor(forward=RIGHT_FWD, backward=RIGHT_BACK, enable=RIGHT_EN,
                      pwm=True, pin_factory=factory)
        left.stop(); right.stop()
        servo = AngularServo(SERVO_PIN, min_angle=-90, max_angle=90,
                             min_pulse_width=0.001, max_pulse_width=0.002,
                             pin_factory=factory)
        servo.angle = SERVO_REST
        trig = OutputDevice(TRIG, initial_value=False, pin_factory=factory)
        echo = InputDevice(ECHO, pull_up=False, pin_factory=factory)
        ultrasonic = UltrasonicReader(trig, echo)
        cap = cv2.VideoCapture(CAMERA_INDEX, cv2.CAP_V4L2)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
        if not cap.isOpened():
            raise RuntimeError('Camera not available. Motors are stopped.')
        cascade = cv2.CascadeClassifier('/usr/share/opencv4/haarcascades/haarcascade_frontalface_default.xml')
        if cascade.empty():
            raise RuntimeError('OpenCV face cascade unavailable.')
        eye_cascade = cv2.CascadeClassifier('/usr/share/opencv4/haarcascades/haarcascade_eye.xml')
        if eye_cascade.empty():
            raise RuntimeError('OpenCV eye cascade unavailable.')

        confirmed_faces = 0
        gaze_away_frames = 0
        last_seen_at = monotonic()
        offer_started = 0.0
        offered_embeddings = []
        locked_embedding = None
        cooldown_until = 0.0
        last_servo_state = None

        print('Candy Buddy ready. Starts STOPPED. Press q to quit.', flush=True)
        if face_recognition is None:
            print('NOTE: face_recognition not installed: served-person memory disabled.', flush=True)
        print('Obstacle distance must be VALID before the wheels will run.', flush=True)

        def motors(command):
            nonlocal last_command
            left.stop(); right.stop()
            if command == 'FORWARD':
                left.forward(MOTOR_SPEED); right.forward(MOTOR_SPEED)
            elif command == 'LEFT':
                left.backward(MOTOR_SPEED * 0.7); right.forward(MOTOR_SPEED * 0.7)
            elif command == 'RIGHT':
                left.forward(MOTOR_SPEED * 0.7); right.backward(MOTOR_SPEED * 0.7)
            if command != last_command:
                print(f'MOTORS: {command}', flush=True)
                last_command = command

        while True:
            # If the processing loop stalls, the prior motor command must not persist.
            # This check runs at the next iteration; hardware emergency stop still needed.
            if monotonic() - last_loop > 1.0:
                motors('STOP')
            last_loop = monotonic()
            ok, frame = cap.read()
            if not ok:
                motors('STOP')
                raise RuntimeError('Camera read failed: stopped wheels.')
            now = monotonic()
            distance = ultrasonic.get()
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, scaleFactor=1.1,
                                             minNeighbors=5, minSize=(45, 45))
            # Avoid switching to another person in multi-person scenes.
            exactly_one_face = len(faces) == 1
            if exactly_one_face:
                x, y, fw, fh = map(int, faces[0])
                confirmed_faces += 1
                last_seen_at = now
                center_error = ((x + fw / 2) - frame.shape[1] / 2) / frame.shape[1]
                roi = gray[y:y+int(fh*.6), x:x+fw]
                eyes = eye_cascade.detectMultiScale(roi, 1.1, 4, minSize=(12, 12))
                # This is only a rough head-facing heuristic, NOT true gaze tracking.
                facing = len(eyes) >= 2
                gaze_away_frames = 0 if facing else gaze_away_frames + 1
                cv2.rectangle(frame, (x,y), (x+fw,y+fh), (0,255,0), 2)
            else:
                confirmed_faces = 0
                gaze_away_frames += 1
                center_error = 0
                facing = False

            safe_distance = distance is not None and distance > OBSTACLE_STOP_CM
            # The sensor is front-facing, so the same rule stops ALL driving, including turning.
            if not safe_distance:
                motors('STOP')
                if state == 'APPROACH':
                    state = 'SEARCH'
            elif state == 'SEARCH':
                motors('STOP')
                if now >= cooldown_until and confirmed_faces >= FACE_FRAMES_TO_APPROACH:
                    # If recognition is available, check served identities before approaching.
                    candidate = face_embedding(frame, faces[0]) if face_recognition else None
                    already_offered = (candidate is not None and any(
                        same_identity(candidate, old) for old in offered_embeddings))
                    if not already_offered:
                        locked_embedding = candidate
                        state = 'APPROACH'
            elif state == 'APPROACH':
                if not exactly_one_face or now - last_seen_at > FACE_LOST_GRACE_SEC:
                    motors('STOP'); state = 'SEARCH'
                elif distance <= TARGET_CM + TOLERANCE_CM:
                    motors('STOP'); state = 'OFFER'; offer_started = now
                elif center_error < -STEERING_DEADZONE:
                    motors('LEFT')
                elif center_error > STEERING_DEADZONE:
                    motors('RIGHT')
                else:
                    motors('FORWARD')
            elif state == 'OFFER':
                motors('STOP')
                if not exactly_one_face or (USE_HEAD_ORIENTATION and gaze_away_frames >= GAZE_FRAMES_TO_HOLD):
                    state = 'HOLD'
                elif now - offer_started >= OFFER_SECONDS:
                    state = 'DONE'; cooldown_until = now + POST_OFFER_COOLDOWN
                    if locked_embedding is not None:
                        offered_embeddings.append(locked_embedding)
                    print('Offer timer completed (candy removal NOT verified).', flush=True)
            elif state == 'HOLD':
                motors('STOP')
                if not exactly_one_face and now - last_seen_at > 3.0:
                    state = 'SEARCH'
                elif exactly_one_face and facing:
                    # A real same-person check is only possible with embeddings.
                    if locked_embedding is not None:
                        current = face_embedding(frame, faces[0])
                        if not same_identity(current, locked_embedding):
                            continue  # remain HOLD; do not switch people
                    offer_started = now  # restart conservative offer timer
                    state = 'OFFER'
            elif state == 'DONE':
                motors('STOP')
                if now >= cooldown_until - POST_OFFER_COOLDOWN + DONE_SECONDS:
                    state = 'SEARCH'
                    locked_embedding = None

            # Present tray only while OFFER/HOLD; stop wheels in both states.
            desired_servo_state = 'OFFER' if state in ('OFFER','HOLD') else 'REST'
            if desired_servo_state != last_servo_state:
                servo.angle = SERVO_OFFER if desired_servo_state == 'OFFER' else SERVO_REST
                last_servo_state = desired_servo_state
                print(f'STATE: {state} | SERVO: {desired_servo_state}', flush=True)

            if SHOW_WINDOW:
                distance_label = 'NO READING' if distance is None else f'{distance:.1f} cm'
                cv2.putText(frame, f'{state} | {distance_label}', (8,22),
                            cv2.FONT_HERSHEY_SIMPLEX, .55, (0,255,255), 2)
                cv2.putText(frame, 'q = STOP + QUIT', (8,frame.shape[0]-10),
                            cv2.FONT_HERSHEY_SIMPLEX, .45, (255,255,255), 1)
                cv2.imshow('Candy Buddy', frame)
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break
            else:
                sleep(.03)
    finally:
        if left: left.stop()
        if right: right.stop()
        if servo:
            try: servo.angle = SERVO_REST; sleep(.3); servo.angle = None
            except Exception: pass
        if ultrasonic: ultrasonic.close()
        if cap: cap.release()
        cv2.destroyAllWindows()
        for dev in (left, right, servo, trig, echo):
            if dev:
                try: dev.close()
                except Exception: pass
        factory.close()
        print('Candy Buddy stopped. GPIO released.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Interrupted by user.', flush=True)
