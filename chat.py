import os
import sqlite3
from contextlib import closing
from pathlib import Path

from agent import ModelError, OrderAgent


def main() -> int:
    names = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")
    missing = [name for name in names if not os.environ.get(name, "").strip()]
    if missing:
        print(f"Задайте переменные окружения: {', '.join(missing)}.")
        return 1

    dump = Path(__file__).with_name("info") / "shop.sql"
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(dump.read_text(encoding="utf-8-sig"))
        agent = OrderAgent(
            connection,
            base_url=os.environ["LLM_BASE_URL"].strip(),
            api_key=os.environ["LLM_API_KEY"].strip(),
            model=os.environ["LLM_MODEL"].strip(),
            prompt_suffix=os.environ.get("LLM_PROMPT_SUFFIX", "").strip(),
        )
        print("Спросите о заказе. /reset — новый диалог, /exit — выход.")
        while True:
            try:
                text = input("Вы: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if text == "/exit":
                break
            if text == "/reset":
                agent.reset()
                print("Начат новый диалог.")
            elif text:
                try:
                    answer = agent.reply(text)
                except ModelError as error:
                    print(f"Ошибка модели: {error}")
                else:
                    print(f"Агент: {answer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
