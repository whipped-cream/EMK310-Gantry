import serial

class CommunicationsHelper:
    def __init__(self, port: str, baud: int):
        self.ser = serial.Serial(port, baud)
        print(f"Serial connected on port: {port}")

    def read(self):
        recv = int.from_bytes(self.ser.read())
        return recv

    def test(self):
        send = 1
        self.ser.write(send.to_bytes())
        recv = int.from_bytes(self.ser.read())
        if recv != send:
            raise Exception("Serial link is broken - Device didnt echo")


def main():
    comms_helper = CommunicationsHelper("/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0", 115200)
    while True:
        lane = comms_helper.read()


if __name__ == "__main__":
    main()