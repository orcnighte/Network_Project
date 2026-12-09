
import socket
from protocol import send_message, recv_message

HOST = "127.0.0.1"
PORT = 2525

client_socket = socket.socket(
    socket.AF_INET,
    socket.SOCK_STREAM
)

client_socket.connect((HOST, PORT))

print("Connected to server!")

# Create request
message = {
    "type": "QUIT"
}

# Send request
send_message(client_socket, message)

# Receive response
response = recv_message(client_socket)

print(f"Server -----> {response}")

client_socket.close()
