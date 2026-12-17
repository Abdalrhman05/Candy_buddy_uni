# Candy Buddy — Face-Aware Mobile Candy-Serving Robot

**Smart Mobile Robots (1306395)** | Applied Science Private University | Phase 2 (2026–2027)

**Team:** Hazem Alalfi, Abdalrhman Jehad, Zaid Khirsat

## Overview
Candy Buddy uses a Raspberry Pi 5, USB camera, HC-SR04 ultrasonic sensor, L298N motor driver, two DC motors, and SG90 servo to detect a face, steer toward it, stop at approximately 50 cm, and present a candy tray. Its control states are SEARCH, APPROACH, OFFER, HOLD, and DONE.

## Current project status
Individual hardware components were tested successfully. **The complete integrated robot was not demonstrated successfully during Phase 2**: connecting the USB camera with all components attached caused a Raspberry Pi undervoltage condition. The source code represents a prototype integration pending stable power and full-system validation.

## Raspberry Pi GPIO (BCM numbering)

| Function | GPIO | Physical pin |
|---|---:|---:|
| L298N ENA | 12 | 32 |
| L298N IN1 | 5 | 29 |
| L298N IN2 | 6 | 31 |
| L298N ENB | 13 | 33 |
| L298N IN3 | 19 | 35 |
| L298N IN4 | 26 | 37 |
| Servo signal | 17 | 11 |
| HC-SR04 TRIG | 23 | 16 |
| HC-SR04 ECHO | 24 | 18 |

**Electrical safety:** HC-SR04 ECHO requires a 5V-to-3.3V divider. Power the servo from an adequately rated regulated supply and connect common grounds. Do not feed 2S lithium-battery voltage into Raspberry Pi 5V/GPIO or the servo directly. Ensure the L298N logic power, motor voltage rating, and jumper settings are correct. Use an accessible power disconnect, supervise tests, and keep wheels raised at first.

## Raspberry Pi OS setup

```bash
sudo apt update
sudo apt install -y python3-opencv opencv-data python3-gpiozero python3-lgpio
```

The project uses OpenCV's cascade files in `/usr/share/opencv4/haarcascades/` on Raspberry Pi OS. If a user-installed OpenCV 5 shadows the OS OpenCV 4, launch using `PYTHONNOUSERSITE=1`.

```bash
PYTHONNOUSERSITE=1 /usr/bin/python3 -u main.py
```

Requires a working Raspberry Pi desktop/display if `SHOW_WINDOW=True`. Press `q` in the video window to stop. Set `SHOW_WINDOW=False` for headless operation. `face_recognition` is optional; without it, per-person served memory is disabled.

## Known limitations
- Full integration is not verified due to an undervoltage issue during Phase 2.
- One forward-facing ultrasonic sensor is not comprehensive collision avoidance.
- Software-timed ultrasonic readings and servo PWM can be noisy.
- Eye detection is a rough head-orientation heuristic, not verified gaze tracking.
- The 10-second offer timer does not confirm that a candy was taken.
- The program is an educational prototype, not a safety-certified mobile robot.
