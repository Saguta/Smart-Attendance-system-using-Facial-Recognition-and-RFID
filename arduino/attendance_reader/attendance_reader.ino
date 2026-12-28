/*
  Smart Attendance card reader: Arduino Mega 2560 + MFRC522 (RC522) RFID module.
  Prints "UID:A1B2C3D4" on the serial port (9600 baud) for each card tapped.
  Library: "MFRC522" by GithubCommunity (install from the Arduino Library Manager).

  Wiring (RC522 -> Mega). The RC522 is a 3.3 V part: do NOT connect VCC to 5 V.
    VCC  -> 3.3V     GND  -> GND      RST -> D5
    SDA  -> D53      SCK  -> D52      MOSI -> D51     MISO -> D50
  The Mega's outputs are 5 V, so for lasting use put a level shifter (or divider)
  on RST, SDA, SCK and MOSI.
  Optional: LED on D7 (with 220 ohm resistor), buzzer on D8.
*/
#include <SPI.h>
#include <MFRC522.h>

const byte SS_PIN = 53, RST_PIN = 5, LED_PIN = 7, BUZZER_PIN = 8;
const unsigned long REPEAT_MS = 3000;  // ignore the same card held on the reader

MFRC522 reader(SS_PIN, RST_PIN);
String lastUid;
unsigned long lastAt = 0;

void setup() {
  Serial.begin(9600);
  SPI.begin();
  reader.PCD_Init();
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  Serial.println("READY");
}

void loop() {
  if (!reader.PICC_IsNewCardPresent() || !reader.PICC_ReadCardSerial()) return;

  String uid;
  for (byte i = 0; i < reader.uid.size; i++) {
    if (reader.uid.uidByte[i] < 0x10) uid += '0';
    uid += String(reader.uid.uidByte[i], HEX);
  }
  uid.toUpperCase();

  if (uid != lastUid || millis() - lastAt > REPEAT_MS) {
    Serial.println("UID:" + uid);
    digitalWrite(LED_PIN, HIGH);
    tone(BUZZER_PIN, 2000, 120);
    delay(200);
    digitalWrite(LED_PIN, LOW);
  }
  lastUid = uid;
  lastAt = millis();
  reader.PICC_HaltA();
  reader.PCD_StopCrypto1();
}
