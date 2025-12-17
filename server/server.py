import argparse
import asyncio

from server.dev_server import DeveloperServer
from server.lobby_server import LobbyServer
from shared.protocol import DEV_HOST, DEV_PORT, LOBBY_HOST, LOBBY_PORT


async def main(dev_host: str, dev_port: int, lobby_host: str, lobby_port: int) -> None:
    dev_server = DeveloperServer(host=dev_host, port=dev_port)
    lobby_server = LobbyServer(host=lobby_host, port=lobby_port)
    await asyncio.gather(dev_server.start(), lobby_server.start())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run developer and lobby servers")
    parser.add_argument("--dev-host", default="0.0.0.0", help="Developer server host")
    parser.add_argument("--dev-port", type=int, default=DEV_PORT, help="Developer server port")
    parser.add_argument("--lobby-host", default="0.0.0.0", help="Lobby server host")
    parser.add_argument("--lobby-port", type=int, default=LOBBY_PORT, help="Lobby server port")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.dev_host, args.dev_port, args.lobby_host, args.lobby_port))
    except KeyboardInterrupt:
        print("Servers stopped.")
