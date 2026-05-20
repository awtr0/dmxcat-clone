ENTTEC_PORT = None        # None = auto-detect from COM port scan; set to e.g. "COM3" or "/dev/ttyACM0" to pin a port
# Note: BAUD_RATE is intentionally absent. The USB CDC interface always runs at
# 115200 baud (handled internally by serial_manager). 250000 is the DMX wire
# speed which the Arduino firmware manages transparently.
SERVER_HOST = "0.0.0.0"  # Listen on all interfaces so phone can connect
SERVER_PORT = 8000
RDM_TIMEOUT = 0.2         # seconds to wait for RDM response
