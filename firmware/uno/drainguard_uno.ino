// DrainGuard bench-rig firmware — Arduino Uno (Tinkercad compatible)
// Simulates drainage flow on a potentiometer (A0), classifies the flow
// band, drives PUMP-01 proportional to flow, latches PUMP-03 on confirmed
// critical, and emits one JSON telemetry line every 5 seconds.

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---- Flow band thresholds (L/min) ----
const float EXPECTED_FLOW_LPM = 100.0;
const float FLOW_HEALTHY_MIN = 80.0;
const float FLOW_MINOR_MIN = 60.0;
const float FLOW_MAJOR_MIN = 40.0;

// ---- Pin map ----
const byte PIN_FLOW_POT = A0;   // flow stand-in potentiometer
const byte PIN_BUTTON   = 2;    // confirm button, INPUT_PULLUP, active low
const byte PIN_RGB_R    = 3;    // RGB red   (PWM, 220 ohm)
const byte PIN_RGB_G    = 5;    // RGB green (PWM, 220 ohm)
const byte PIN_RGB_B    = 6;    // RGB blue  (PWM, 220 ohm)
const byte PIN_PUMP01   = 9;    // PUMP-01 driver (PWM, TIP120/2N2222 + 1N4007)
const byte PIN_PUMP03   = 10;   // PUMP-03 relay IN
const byte PIN_LED      = 13;   // telemetry heartbeat LED

// ---- Timing (non-blocking) ----
const unsigned long TICK_MS        = 100;   // sampling / control tick
const unsigned long LCD_MS         = 250;   // LCD refresh period
const unsigned long BLINK_MS       = 250;   // 2 Hz critical blink (toggle)
const unsigned long TELEMETRY_MS   = 5000;  // JSON telemetry period
const unsigned long DEBOUNCE_MS    = 30;    // button debounce

LiquidCrystal_I2C lcd(0x27, 16, 2);

enum Band { BAND_HEALTHY, BAND_MINOR, BAND_MAJOR, BAND_CRITICAL };

float flow_lpm = 0.0;
Band  band     = BAND_HEALTHY;
int   pump01Pwm = 0;
bool  pump03On  = false;
bool  confirmed = false;   // set by button press since entering critical

unsigned long lastTick      = 0;
unsigned long lastLcd       = 0;
unsigned long lastBlink     = 0;
unsigned long lastTelemetry = 0;
bool          blinkOn       = false;

int           btnStable     = HIGH;  // debounced button state
int           btnRaw        = HIGH;  // last raw reading
unsigned long btnChanged    = 0;

void setup() {
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  pinMode(PIN_RGB_R, OUTPUT);
  pinMode(PIN_RGB_G, OUTPUT);
  pinMode(PIN_RGB_B, OUTPUT);
  pinMode(PIN_PUMP01, OUTPUT);
  pinMode(PIN_PUMP03, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_PUMP03, LOW);

  lcd.init();
  lcd.backlight();

  Serial.begin(9600);  // telemetry only: no banners, no debug prints
}

// Average 8 ADC samples and map to 0.0..100.0 L/min (one decimal kept in float).
float readFlow() {
  long acc = 0;
  for (int i = 0; i < 8; i++) acc += analogRead(PIN_FLOW_POT);
  float raw = acc / 8.0;
  float f = raw * 100.0 / 1023.0;
  return f;
}

Band classify(float f) {
  if (f >= FLOW_HEALTHY_MIN) return BAND_HEALTHY;
  if (f >= FLOW_MINOR_MIN)   return BAND_MINOR;
  if (f >= FLOW_MAJOR_MIN)   return BAND_MAJOR;
  return BAND_CRITICAL;
}

const char* bandName(Band b) {
  switch (b) {
    case BAND_HEALTHY:  return "healthy";
    case BAND_MINOR:    return "minor";
    case BAND_MAJOR:    return "major";
    default:            return "critical";
  }
}

// Debounced confirm button: returns true once per confirmed press.
bool confirmPressed() {
  int raw = digitalRead(PIN_BUTTON);
  if (raw != btnRaw) { btnRaw = raw; btnChanged = millis(); }
  if (millis() - btnChanged >= DEBOUNCE_MS && raw != btnStable) {
    btnStable = raw;
    if (btnStable == LOW) return true;  // active-low press
  }
  return false;
}

void setRgb(byte r, byte g, byte b) {
  analogWrite(PIN_RGB_R, r);
  analogWrite(PIN_RGB_G, g);
  analogWrite(PIN_RGB_B, b);
}

void updateRgb(unsigned long now) {
  if (band == BAND_CRITICAL) {
    if (now - lastBlink >= BLINK_MS) { lastBlink = now; blinkOn = !blinkOn; }
    if (blinkOn) setRgb(255, 0, 0); else setRgb(0, 0, 0);  // red blinking at 2 Hz
  } else {
    switch (band) {
      case BAND_HEALTHY: setRgb(0, 255, 0);    break;  // green
      case BAND_MINOR:   setRgb(255, 255, 0);  break;  // yellow
      case BAND_MAJOR:   setRgb(255, 100, 0);  break;  // orange
      default: break;
    }
  }
}

void updateLcd() {
  char line1[17];
  // Line 1: live flow, e.g. "Flow 72.4 L/min"
  char num[8];
  dtostrf(flow_lpm, 1, 1, num);
  snprintf(line1, sizeof(line1), "Flow %s L/min", num);
  lcd.setCursor(0, 0);
  lcd.print(line1);
  // pad to 16 chars to erase stale digits
  int len = strlen(line1);
  for (int i = len; i < 16; i++) lcd.print(' ');

  lcd.setCursor(0, 1);
  char line2[17];
  if (band == BAND_CRITICAL && !confirmed) {
    snprintf(line2, sizeof(line2), "DEPLOY PUMP-03?");
  } else {
    snprintf(line2, sizeof(line2), "%s P3:%s",
             band == BAND_CRITICAL ? "CRITICAL" :
             band == BAND_MAJOR   ? "MAJOR"    :
             band == BAND_MINOR   ? "MINOR"    : "HEALTHY",
             pump03On ? "ON" : "OFF");
  }
  lcd.print(line2);
  len = strlen(line2);
  for (int i = len; i < 16; i++) lcd.print(' ');
}

void printTelemetry() {
  digitalWrite(PIN_LED, HIGH);  // heartbeat pulse on each serial line

  float deficit = round((EXPECTED_FLOW_LPM - flow_lpm) / EXPECTED_FLOW_LPM * 100.0 * 100.0) / 100.0;
  int pump01Pct = (int)round(pump01Pwm * 100.0 / 255.0);

  char flowStr[8], defStr[10];
  dtostrf(flow_lpm, 1, 1, flowStr);
  dtostrf(deficit, 1, 2, defStr);
  // Trim trailing zeros so 27.60 prints as 27.6 (value already rounded to 2 dp).
  int n = strlen(defStr);
  while (n > 1 && defStr[n - 1] == '0' && strchr(defStr, '.') != NULL) defStr[--n] = '\0';
  if (n > 0 && defStr[n - 1] == '.') defStr[n - 1] = '\0';

  Serial.print("{\"t_ms\":");
  Serial.print(millis());
  Serial.print(",\"flow_lpm\":");
  Serial.print(flowStr);
  Serial.print(",\"band\":\"");
  Serial.print(bandName(band));
  Serial.print("\",\"deficit_pct\":");
  Serial.print(defStr);
  Serial.print(",\"pump01_pct\":");
  Serial.print(pump01Pct);
  Serial.print(",\"pump03\":");
  Serial.print(pump03On ? 1 : 0);
  Serial.print(",\"confirmed\":");
  Serial.print(confirmed ? 1 : 0);
  Serial.println("}");

  digitalWrite(PIN_LED, LOW);
}

void loop() {
  unsigned long now = millis();

  // Confirm button only matters while critical.
  if (confirmPressed() && band == BAND_CRITICAL) {
    confirmed = true;
  }

  // Control tick: sample flow, classify, drive pumps and latch logic.
  if (now - lastTick >= TICK_MS) {
    lastTick = now;

    flow_lpm = readFlow();
    Band prevBand = band;
    band = classify(flow_lpm);

    if (band == BAND_CRITICAL && prevBand != BAND_CRITICAL) {
      confirmed = false;  // just entered critical: require fresh confirmation
    }

    // PUMP-01 speed follows flow: 60..255 PWM on D9.
    pump01Pwm = map((int)(flow_lpm * 10.0), 0, 1000, 60, 255);
    analogWrite(PIN_PUMP01, pump01Pwm);

    // PUMP-03 latches ON only when critical AND confirmed;
    // clears after one full healthy tick.
    if (band == BAND_CRITICAL && confirmed) {
      pump03On = true;
    } else if (band == BAND_HEALTHY) {
      pump03On = false;
      confirmed = false;
    } else if (band != BAND_CRITICAL) {
      pump03On = false;
    }
    digitalWrite(PIN_PUMP03, pump03On ? HIGH : LOW);
  }

  updateRgb(now);

  if (now - lastLcd >= LCD_MS) {
    lastLcd = now;
    updateLcd();
  }

  if (now - lastTelemetry >= TELEMETRY_MS) {
    lastTelemetry = now;
    printTelemetry();
  }
}
