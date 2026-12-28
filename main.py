"""Start DiskSpace and open it in the browser."""

import argparse
import sys
import webbrowser

from diskspace.server import create_server


def port_number(text: str) -> int:
    if not text.isdecimal() or int(text) > 65535:
        raise argparse.ArgumentTypeError("the port must be a number from 0 to 65535")
    return int(text)


def main() -> None:
    parser = argparse.ArgumentParser(description="See what is taking up space on this computer.")
    parser.add_argument("--port", type=port_number, default=0, help="port to use (default: any free port)")
    parser.add_argument("--no-browser", action="store_true", help="print the address without opening it")
    args = parser.parse_args()

    try:
        server = create_server(args.port)
    except OSError as error:
        sys.exit(f"Could not start on port {args.port}: {error.strerror}")

    print(f"DiskSpace is running at {server.url}\nPress Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.scanner.cancel()
        server.server_close()


if __name__ == "__main__":
    main()
