/*
  DMXcat Arduino Firmware
  Arduino Pro Micro (ATmega32U4, 5V/16MHz) - Enttec USB Pro API Emulation

  This firmware makes an Arduino Pro Micro + MAX485 RS-485 transceiver appear as an
  Enttec DMX USB Pro to the Windows PC, enabling DMX and RDM communication.

  ================================================================================
  HARDWARE CONNECTIONS
  ================================================================================

  Arduino Pro Micro ← → MAX485/SN75176 RS-485 Transceiver:

    Arduino Pin 1 (TX1)   → MAX485 pin 4 (DI - Driver Input)
    Arduino Pin 0 (RX1)   → MAX485 pin 1 (RO - Receiver Output)
    Arduino Pin D2        → MAX485 pins 2+3 (RE + DE, tied together for direction control)
    Arduino VCC (5V)      → MAX485 pin 8
    Arduino GND           → MAX485 pin 5

  MAX485 RS-485 to XLR DMX Output:

    MAX485 pin 6 (A/RS485+) → XLR pin 3 (DMX Data+)
    MAX485 pin 7 (B/RS485-) → XLR pin 2 (DMX Data-)
    XLR pin 1              → GND

  Direction Control (Pin D2):
    - HIGH: Transmit mode (DE=1, RE=1) - Arduino sends DMX/RDM
    - LOW:  Receive mode (DE=0, RE=0)  - Arduino listens for RDM responses

  RS-485 Termination:
    - Place a 120-ohm resistor between MAX485 pins 6 and 7 at the END of the
      DMX daisy chain (last fixture or terminator plug).

  ================================================================================
  COMMUNICATION
  ================================================================================

  Serial (USB CDC):
    - Communicates with Windows PC running the Python DMXcat server
    - Baud rate auto-negotiated by CDC (typical 9600 baud, but CDC ignores this)
    - Protocol: Enttec USB Pro API frame format

  Serial1 (Hardware UART, pins TX1/RX1):
    - DMX/RDM communication at 250,000 baud
    - Format: 8 data bits, 2 stop bits, no parity (SERIAL_8N2)
    - TX1 (pin 1): Sends DMX/RDM data
    - RX1 (pin 0): Receives RDM responses

  ================================================================================
  ENTTEC USB PRO API PROTOCOL
  ================================================================================

  Frame Format: 0x7E [label] [len_LSB] [len_MSB] [data...] 0xE7

    0x7E        - Start of Frame (SOF)
    label       - Message type (1 byte)
    len_LSB     - Data length low byte (little-endian)
    len_MSB     - Data length high byte
    data        - Variable-length payload (len_LSB | (len_MSB << 8) bytes)
    0xE7        - End of Frame (EOF)

  Supported Labels:

    Label 6:  Send DMX
              - Data: 513 bytes [start code (0x00) + 512 DMX channels]
              - Action: Generate DMX break + MAB, then transmit data
              - Response: None

    Label 11: Send RDM Request
              - Data: RDM packet bytes (variable length, typically 24-36 bytes)
              - Action: Switch to TX, send RDM, wait up to 200ms for response
              - Response: Wrap response in Label 12 frame

    Label 12: Receive RDM Response
              - Data: RDM response bytes (Arduino sends this to PC)
              - Action: None (Arduino generates this in response to Label 11)

    Label 14: Get Widget Parameters
              - Data: Empty (0 bytes)
              - Action: Return firmware version and timing parameters
              - Response: 7 bytes {0x01, 0x2C, 0x00, 0x00, 0x00, 0xE8, 0x03}
                          (version 1.44, break time 232µs, MAB time 1000µs)

  ================================================================================
  DMX TIMING
  ================================================================================

  DMX512 standard timing:
    - Break (low period):    176 microseconds minimum
    - MAB (Mark After Break): 12 microseconds minimum
    - Bit rate:              250,000 baud
    - Start code:            0x00 (transmitted first)
    - Channels:              512 (bytes 1-512)

  Method: Manually toggle TX pin to generate break since ATmega32U4 UART doesn't
  have a dedicated break transmission feature. This is the standard approach for
  Arduino platforms:

    1. End the UART (Serial1.end())
    2. Set TX pin (pin 1) as output
    3. Pull TX LOW for 176µs (break)
    4. Pull TX HIGH for 12µs (MAB)
    5. Reinitialize Serial1 at 250,000 baud

  ================================================================================
  RDM HANDLING
  ================================================================================

  RDM (Remote Device Management) differences from DMX:

    - NO break generation before RDM packets (unlike DMX)
    - Bidirectional communication: Arduino sends request, waits for response
    - 200ms timeout for response (spec allows variable timeout)
    - Responses wrapped in Label 12 frame
    - Direction pin controls TX/RX mode during RDM dialogue

  RDM Request Flow:
    1. Receive Label 11 frame with RDM packet
    2. Set direction pin HIGH (TX mode)
    3. Send RDM packet bytes to Serial1
    4. Flush Serial1 to ensure transmission
    5. Set direction pin LOW (RX mode)
    6. Wait up to 200ms for response bytes on Serial1
    7. Wrap response in Label 12 frame
    8. Send response back to PC via Serial (USB)

  ================================================================================
*/

// Pin definitions
#define DIRECTION_PIN 2       // D2: RS-485 direction control (HIGH=TX, LOW=RX)
#define DMX_TX_PIN 1          // TX1 on Pro Micro - used for DMX break generation
#define RDM_RESPONSE_TIMEOUT 200  // milliseconds

// Enttec USB Pro API frame bytes
#define SOF 0x7E              // Start of Frame
#define EOF_BYTE 0xE7         // End of Frame

// Message labels
#define LABEL_SEND_DMX 6
#define LABEL_SEND_RDM 11
#define LABEL_RECEIVE_RDM 12
#define LABEL_GET_PARAMS 14

// Buffer sizes
#define MAX_FRAME_DATA 600    // Maximum data payload size (DMX is 513, RDM typically < 100)
#define SERIAL_BUFFER_TIMEOUT 100  // milliseconds for serial reads


void setup() {
  // Initialize USB serial (CDC auto-negotiates baud rate, so rate is ignored)
  Serial.begin(9600);  // Baud rate ignored by CDC, but required for Serial.begin()

  // Initialize hardware UART for DMX/RDM at 250,000 baud, 8N2 (8 data, no parity, 2 stop)
  Serial1.begin(250000, SERIAL_8N2);

  // Set up direction control pin
  pinMode(DIRECTION_PIN, OUTPUT);
  digitalWrite(DIRECTION_PIN, LOW);  // Start in RX mode (listening)
}


void loop() {
  // Check if USB serial has data and minimum frame header is available
  if (Serial.available() < 4) {
    return;
  }

  // Peek at first byte to check for SOF without consuming it yet
  // (This allows us to stay in sync if garbage arrives on serial)
  if (Serial.peek() != SOF) {
    Serial.read();  // Consume the non-SOF byte and try again
    return;
  }

  // We have SOF, consume it
  Serial.read();  // Read SOF (0x7E)

  // Read frame header
  uint8_t label = Serial.read();
  uint8_t lenLSB = Serial.read();
  uint8_t lenMSB = Serial.read();
  uint16_t dataLen = lenLSB | (lenMSB << 8);

  // Validate data length (reasonable upper bound to prevent buffer overflow)
  if (dataLen > MAX_FRAME_DATA) {
    return;  // Frame too large, discard
  }

  // Read data payload with timeout
  uint8_t data[MAX_FRAME_DATA] = {0};
  unsigned long byteStartTime = millis();

  for (uint16_t i = 0; i < dataLen; i++) {
    // Wait for next data byte with timeout
    byteStartTime = millis();
    while (!Serial.available()) {
      if (millis() - byteStartTime > SERIAL_BUFFER_TIMEOUT) {
        return;  // Timeout waiting for data byte
      }
    }
    data[i] = Serial.read();
  }

  // Wait for and verify EOF byte with timeout
  byteStartTime = millis();
  while (!Serial.available()) {
    if (millis() - byteStartTime > SERIAL_BUFFER_TIMEOUT) {
      return;  // Timeout waiting for EOF
    }
  }

  uint8_t eof = Serial.read();
  if (eof != EOF_BYTE) {
    return;  // Invalid EOF marker, discard frame
  }

  // Dispatch to appropriate handler based on label
  switch (label) {
    case LABEL_SEND_DMX:
      handleSendDMX(data, dataLen);
      break;

    case LABEL_SEND_RDM:
      handleSendRDM(data, dataLen);
      break;

    case LABEL_GET_PARAMS:
      handleGetParams();
      break;

    default:
      // Unknown label, ignore
      break;
  }
}


/*
  Handle Label 6: Send DMX

  Receives 513 bytes (1 start code + 512 channels) and transmits them as a DMX frame.
  Generates DMX break (176µs LOW + 12µs MAB HIGH) before sending data.
*/
void handleSendDMX(uint8_t* data, uint16_t dataLen) {
  // Validate data length
  if (dataLen != 513) {
    return;  // DMX requires exactly 513 bytes (start code + 512 channels)
  }

  // Ensure we're in TX mode
  digitalWrite(DIRECTION_PIN, HIGH);

  // Generate DMX break by manually toggling TX pin
  sendDMXBreak();

  // Send all 513 bytes (start code + 512 channels)
  for (uint16_t i = 0; i < dataLen; i++) {
    Serial1.write(data[i]);
  }

  // Ensure all bytes are transmitted before switching modes
  Serial1.flush();

  // Switch back to RX mode for listening to RDM responses
  digitalWrite(DIRECTION_PIN, LOW);
}


/*
  Handle Label 11: Send RDM Request

  Receives RDM packet bytes and transmits them as an RDM request.
  Waits up to 200ms for an RDM response and wraps it in a Label 12 frame.

  Unlike DMX, RDM does NOT use a break. RDM is sent as-is, and we wait for a response.
*/
void handleSendRDM(uint8_t* data, uint16_t dataLen) {
  // Validate RDM packet length (RDM is typically 24-36 bytes, but can vary)
  // Reasonable range: 6 to 255 bytes
  if (dataLen < 6 || dataLen > 255) {
    return;  // Invalid RDM packet length
  }

  // Set direction pin HIGH (TX mode)
  digitalWrite(DIRECTION_PIN, HIGH);

  // Send RDM packet bytes
  for (uint16_t i = 0; i < dataLen; i++) {
    Serial1.write(data[i]);
  }

  // Flush to ensure transmission is complete
  Serial1.flush();

  // Set direction pin LOW (RX mode) to listen for response
  digitalWrite(DIRECTION_PIN, LOW);

  // Wait up to 200ms for RDM response bytes
  unsigned long startTime = millis();
  uint8_t responseBuffer[256] = {0};
  uint16_t responseLen = 0;
  bool responseStarted = false;

  while (millis() - startTime < RDM_RESPONSE_TIMEOUT) {
    if (Serial1.available()) {
      if (!responseStarted) {
        responseStarted = true;
        startTime = millis();  // Reset only when first byte arrives
      }
      // Read response byte
      responseBuffer[responseLen] = Serial1.read();
      responseLen++;

      // Prevent buffer overflow
      if (responseLen >= 255) {
        break;
      }
    }
  }

  // Wrap response in Label 12 frame and send back to PC
  sendFrame(LABEL_RECEIVE_RDM, responseBuffer, responseLen);
}


/*
  Handle Label 14: Get Widget Parameters

  Requests firmware information and timing parameters.
  Responds with 7 bytes containing version and timing configuration.
*/
void handleGetParams() {
  // Firmware version and parameters
  // Byte 0: Protocol version (0x01)
  // Byte 1: Firmware version MSB (0x2C = 44 decimal, version 1.44)
  // Byte 2: Firmware version LSB (0x00)
  // Byte 3: DMX break time (176µs, encoded as byte)
  // Byte 4: MAB time (12µs, encoded as byte)
  // Byte 5: RDM response time (232µs, lower byte)
  // Byte 6: RDM response time (1000µs, upper byte = 0x03)

  uint8_t params[7] = {0x01, 0x2C, 0x00, 0x00, 0x00, 0xE8, 0x03};
  sendFrame(LABEL_GET_PARAMS, params, 7);
}


/*
  Send DMX Break

  Generates the DMX break sequence by manually controlling the TX pin.
  Sequence:
    1. Disable UART to release TX pin control
    2. Set TX pin LOW for 176µs (break period)
    3. Set TX pin HIGH for 12µs (Mark After Break / MAB)
    4. Re-enable UART
*/
void sendDMXBreak() {
  // Disable Serial1 to release TX pin control
  Serial1.end();

  // Set TX pin (pin 1) as output
  pinMode(DMX_TX_PIN, OUTPUT);

  // Pull TX LOW for break (minimum 176µs)
  digitalWrite(DMX_TX_PIN, LOW);
  delayMicroseconds(176);

  // Pull TX HIGH for MAB (minimum 12µs)
  digitalWrite(DMX_TX_PIN, HIGH);
  delayMicroseconds(12);

  // Re-initialize Serial1 at 250,000 baud, 8N2
  // The UART takes control of the TX pin automatically on initialization
  Serial1.begin(250000, SERIAL_8N2);
}


/*
  Send Response Frame

  Constructs and transmits an Enttec USB Pro API frame back to the PC.
  Format: 0x7E [label] [len_LSB] [len_MSB] [data...] 0xE7
*/
void sendFrame(uint8_t label, uint8_t* payload, uint16_t payloadLen) {
  // Start of Frame
  Serial.write(SOF);

  // Label
  Serial.write(label);

  // Length (little-endian)
  Serial.write(payloadLen & 0xFF);        // Low byte
  Serial.write((payloadLen >> 8) & 0xFF); // High byte

  // Payload
  for (uint16_t i = 0; i < payloadLen; i++) {
    Serial.write(payload[i]);
  }

  // End of Frame
  Serial.write(EOF_BYTE);
}
