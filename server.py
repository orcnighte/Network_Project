
import socket
from protocol import send_message, recv_message

HOST = "0.0.0.0"
PORT = 2525

server_socket = socket.socket(
    socket.AF_INET,
    socket.SOCK_STREAM
)

server_socket.setsockopt(
    socket.SOL_SOCKET,
    socket.SO_REUSEADDR,
    1
)

server_socket.bind((HOST, PORT))
server_socket.listen(5)

print("Server is running...")

conn, addr = server_socket.accept()

print("Connected:", addr)

# Receive request
message = recv_message(conn)

print(f"Client -----> {message}")

# Create response
response = {
    "type": "QUIT",
    "code": 200
}

# Send response
send_message(conn, response)

conn.close()
server_socket.close()
