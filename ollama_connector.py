import argparse
import json

from local_ai_provider import check_ollama_connection


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a local Ollama endpoint.")
    parser.add_argument("--base-url", dest="base_url", default=None, help="Ollama base URL, e.g. http://127.0.0.1:11434")
    args = parser.parse_args()

    result = check_ollama_connection(args.base_url)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()