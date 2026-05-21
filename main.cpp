#include <Arduino.h>

// ============================================================
//  10-Lane Race Timer — ESP32 (Original I think), ESP-32-WROOM board
//  Lanes 1-9 are wired to digital pins.
//  Connect the other side of each sensor to GND.
//  Timing data is sent over Serial at 115200 baud.
// ============================================================

constexpr uint8_t DEFAULT_STATE = LOW;
constexpr uint8_t ON_STATE = HIGH;

// constexpr int NUM_LANES    = 10;
// const uint8_t LANE_PINS[NUM_LANES] = {13, 12, 14, 27, 26, 25, 33, 32, 5, 18};
// uint8_t last_state[NUM_LANES] = {DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE, DEFAULT_STATE};

constexpr int NUM_LANES    = 1;
constexpr uint8_t LANE_PINS[NUM_LANES] = {18};
uint8_t last_state[NUM_LANES] = {DEFAULT_STATE};
char debug_buffer[128];


// ── Protocol ──────────────────────────────────────────────
// Host → Arduino:
// any byte -> echos
// Arduino -> Host:
// Sends lane number when object first detected. Does not trigger when object leaves
// ──────────────────────────────────────────────────────────


void setup() {
    Serial.begin(115200);
    for (const uint8_t lane_pin : LANE_PINS) {
        pinMode(lane_pin, INPUT_PULLUP);
    }
}

void loop() {
    // ── Handle incoming Serial commands ──────────────────────
    while (Serial.available()) {
        // Echo for liveness check
        const uint8_t read = Serial.read();
        Serial.write(read);
    }

    // ── Poll each lane ────────────────────────────────────────
    for (uint8_t i = 0; i < NUM_LANES; i++) {
        // sprintf(debug_buffer, "Checking lane: %d", i);
        // Serial.println(debug_buffer);

        uint8_t any_on = false;
        for (uint8_t j = 0; j < 1; j++)
        {
            const uint8_t lane_pin = LANE_PINS[i + j];
            const uint8_t lane_state = digitalRead(lane_pin);
            // sprintf(debug_buffer, "Lane pin: %d, lane_state: %d", lane_pin, lane_state);
            // Serial.println(debug_buffer);
            if (lane_state != DEFAULT_STATE)
            {
                // Serial.println("Lane state not default.");
                any_on = true;
                if (last_state[i] != lane_state)
                {
                    // Serial.println("Last state not equal to current state. Informing host");
                    Serial.write(i + 1);
                }
                last_state[i] = ON_STATE;
            }
        }
        if (!any_on)
        {
            // Serial.println("No sensors were on. Resetting watch to default state");
            last_state[i] = DEFAULT_STATE;
        }
    }
}