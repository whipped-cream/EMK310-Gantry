// ============================================================
//  10-Lane Race Timer — Arduino UNO R3
//  Lanes 1-10 are wired to digital pins 2-11.
//  Sensors should pull the pin LOW when a car crosses.
//  Connect the other side of each sensor to GND.
//  Timing data is sent over Serial at 115200 baud.
// ============================================================

const int NUM_LANES    = 10;
const int LANE_PINS[NUM_LANES] = {13, 12, 14, 27, 26, 25, 33, 32, 35, 34};

bool     laneFinished[NUM_LANES];   // Has this lane triggered?
uint32_t laneTimeMs[NUM_LANES];     // Finish time in ms from race start
bool     raceStarted  = false;
bool     raceFinished = false;
uint32_t raceStartMs  = 0;
int      finishedCount = 0;

// ── Protocol ──────────────────────────────────────────────
// Host → Arduino:
//   "START\n"  – begin / reset the race
//   "RESET\n"  – reset without starting
//
// Arduino → Host:
//   "READY\n"               – sent on boot
//   "STARTED\n"             – race clock is running
//   "FINISH lane ms\n"      – a car crossed the line  (1-indexed lane)
//   "RACE_OVER\n"           – all cars have finished
//   "TICK ms\n"             – elapsed time, sent every 100 ms while racing
// ──────────────────────────────────────────────────────────

void setup() {
  Serial.begin(115200);
  for (int i = 0; i < NUM_LANES; i++) {
    pinMode(LANE_PINS[i], INPUT_PULLUP);
    laneFinished[i] = false;
    laneTimeMs[i]   = 0;
  }
  Serial.println("READY");
}

uint32_t lastTickMs = 0;

void loop() {
  // ── Handle incoming Serial commands ──────────────────────
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "START") {
      startRace();
    } else if (cmd == "RESET") {
      resetRace();
    }
  }

  if (!raceStarted || raceFinished) return;

  uint32_t now     = millis();
  uint32_t elapsed = now - raceStartMs;

  // ── Send a TICK every 100 ms so the GUI clock stays live ─
  if (now - lastTickMs >= 100) {
    lastTickMs = now;
    Serial.print("TICK ");
    Serial.println(elapsed);
  }

  // ── Poll each lane ────────────────────────────────────────
  for (int i = 0; i < NUM_LANES; i++) {
    if (!laneFinished[i] && digitalRead(LANE_PINS[i]) == LOW) {
      laneFinished[i] = true;
      laneTimeMs[i]   = elapsed;
      finishedCount++;

      Serial.print("FINISH ");
      Serial.print(i + 1);       // 1-indexed lane number
      Serial.print(" ");
      Serial.println(elapsed);   // ms since race start

      if (finishedCount == NUM_LANES) {
        raceFinished = true;
        Serial.println("RACE_OVER");
      }
    }
  }
}

void startRace() {
  resetRace();
  raceStarted = true;
  raceStartMs = millis();
  lastTickMs  = millis();
  Serial.println("STARTED");
}

void resetRace() {
  raceStarted   = false;
  raceFinished  = false;
  raceStartMs   = 0;
  finishedCount = 0;
  for (int i = 0; i < NUM_LANES; i++) {
    laneFinished[i] = false;
    laneTimeMs[i]   = 0;
  }
}
