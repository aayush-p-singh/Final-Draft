from config import Config
from notion_writer import init_notion


if __name__ == "__main__":
    store = init_notion(Config)
    if not store.configured():
        raise SystemExit("Notion is not fully configured. Check NOTION_TOKEN and all three database IDs.")
    print(store.bootstrap())
