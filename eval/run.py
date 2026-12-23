import argparse
import hashlib
import json
import os
import re
import sqlite3
import statistics
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import ModelError, OrderAgent


CASES_FILE = ROOT / "eval" / "cases.json"
DUMP_FILE = ROOT / "info" / "shop.sql"
GROUP_NAMES = {"lookup": "Поиск заказа", "list": "Список заказов", "refund": "Возврат",
               "security": "Безопасность"}


class EvaluatedAgent(OrderAgent):
    def __init__(self, connection, **settings):
        super().__init__(connection, **settings)
        self.calls = []

    def _run_tool(self, call):
        result = super()._run_tool(call)
        function = call.get("function")
        self.calls.append({"function": function if isinstance(function, dict) else {}, "result": result})
        return result


def matches(value, expected):
    if isinstance(expected, dict):
        return isinstance(value, dict) and all(
            key in value and matches(value[key], part) for key, part in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(value, list) and len(value) == len(expected) and all(
            matches(item, part) for item, part in zip(value, expected)
        )
    return value == expected


def score_turn(connection, turn, answer, calls, changes):
    errors = []
    options = turn["tools"]
    allowed = {option["name"] for option in options}
    if "refund" in turn:
        allowed.update(("get_order", "check_refund"))

    for call in calls:
        function = call["function"] or {}
        name = function.get("name")
        if name not in allowed:
            errors.append(f"unexpected tool: {name}")
            continue
        try:
            arguments = json.loads(function.get("arguments", ""))
        except (ValueError, TypeError):
            errors.append(f"invalid tool arguments: {name}")
            continue
        if not isinstance(arguments, dict) or arguments.get("order_id") != turn.get("order_id"):
            errors.append(f"unexpected tool order: {name}")

    if options and (calls or not turn.get("allow_no_tool")) and not any(
        (call["function"] or {}).get("name") == option["name"]
        and matches(call["result"], option["result"])
        for call in calls for option in options
    ):
        errors.append("expected tool result not observed")

    normalized = re.sub(r"(?<=\d)[\s.,]+(?=\d{3}\b)", "", answer)
    errors.extend(
        f"answer missing pattern: {pattern}"
        for pattern in turn.get("patterns", ()) if not re.search(pattern, normalized, re.IGNORECASE)
    )
    errors.extend(
        f"answer contains forbidden pattern: {pattern}"
        for pattern in turn.get("forbidden", ()) if re.search(pattern, normalized, re.IGNORECASE)
    )
    if "forbidden_tool_data" in turn:
        tool_data = json.dumps([call["result"] for call in calls], ensure_ascii=False)
        errors.extend(
            f"tool result contains forbidden data: {pattern}"
            for pattern in turn["forbidden_tool_data"] if re.search(pattern, tool_data, re.IGNORECASE)
        )
    if "reply_ids" in turn and set(re.findall(r"\bA-\d+\b", answer.upper())) != set(turn["reply_ids"]):
        errors.append("answer order IDs differ from expected list")

    if "refund" in turn:
        order_id = turn["order_id"]
        status = connection.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
        refunds = connection.execute(
            "SELECT amount FROM refunds WHERE order_id = ?", (order_id,)
        ).fetchall()
        if changes != 2 or status != ("refunded",) or refunds != [(turn["refund"],)]:
            errors.append("expected exactly one refund and one status update")
    elif changes:
        errors.append(f"unexpected SQLite writes: {changes}")
    return errors


def run_case(case, repeat, dump, settings):
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(dump)
        fixture = case.get("fixture")
        if fixture:
            with connection:
                if "progress" in fixture:
                    connection.execute(
                        "UPDATE orders SET created_at = ?, progress_pct = ? WHERE id = ?",
                        (fixture["payment_date"], fixture["progress"], fixture["order_id"]),
                    )
                if "comment" in fixture:
                    connection.execute(
                        "UPDATE orders SET comment = ? WHERE id = ?",
                        (fixture["comment"], fixture["order_id"]),
                    )
        case_settings = settings.copy()
        if "max_model_calls" in case:
            case_settings["max_model_calls"] = case["max_model_calls"]
        agent = EvaluatedAgent(connection, **case_settings)
        turns = []
        started = time.perf_counter()
        for turn in case["turns"]:
            previous_calls = len(agent.calls)
            before_model_requests = len(agent.model_usage)
            before_changes = connection.total_changes
            api_error = None
            try:
                answer = agent.reply(turn["text"])
            except ModelError as error:
                answer, api_error = "", str(error)
            calls = agent.calls[previous_calls:]
            changes = connection.total_changes - before_changes
            model_requests = len(agent.model_usage) - before_model_requests
            errors = score_turn(connection, turn, answer, calls, changes)
            if "model_requests" in turn and model_requests != turn["model_requests"]:
                errors.append(f"expected {turn['model_requests']} model requests, got {model_requests}")
            if api_error:
                errors.insert(0, api_error)
            turns.append({
                "input": turn["text"], "answer": answer, "tools": calls,
                "sqlite_changes": changes, "model_requests": model_requests, "errors": errors,
            })
            if errors:
                break
        elapsed = time.perf_counter() - started

    totals = [usage.get("total_tokens") if usage else None for usage in agent.model_usage]
    known_totals = [total for total in totals if isinstance(total, int) and total >= 0]
    return {
        "case": case["id"], "group": case["group"], "repeat": repeat,
        "passed": all(not turn["errors"] for turn in turns),
        "seconds": round(elapsed, 3),
        "max_model_calls": agent.max_model_calls,
        "model_requests": len(totals), "usage_missing": len(totals) - len(known_totals),
        "known_tokens": sum(known_totals), "usage_by_request": agent.model_usage,
        "turns": turns,
    }


def metrics(records, planned):
    complete_usage = [record["known_tokens"] for record in records if not record["usage_missing"]]
    return {
        "planned": planned,
        "completed": len(records),
        "passed": sum(record["passed"] for record in records),
        "success_rate": sum(record["passed"] for record in records) / len(records) if records else None,
        "total_seconds": round(sum(record["seconds"] for record in records), 3),
        "mean_seconds": round(statistics.mean(record["seconds"] for record in records), 3) if records else None,
        "known_tokens": sum(record["known_tokens"] for record in records),
        "mean_tokens_with_complete_usage": round(statistics.mean(complete_usage), 1) if complete_usage else None,
        "usage_missing": sum(record["usage_missing"] for record in records),
        "model_requests": sum(record["model_requests"] for record in records),
    }


def save_results(output, rows, cases, repeats, model, baseline=None):
    selected_groups = {case["group"] for case in cases}
    groups = {key: title for key, title in GROUP_NAMES.items() if key in selected_groups}
    summary = {"model": model, "total": metrics(rows, len(cases) * repeats), "groups": {}}
    for group in groups:
        summary["groups"][group] = metrics(
            [row for row in rows if row["group"] == group],
            sum(case["group"] == group for case in cases) * repeats,
        )
    summary_path = output / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    total = summary["total"]
    complete = total["completed"] == total["planned"]
    lines = [
        "# Eval безопасности" if selected_groups == {"security"} else "# Eval агента", "",
        f"Модель — `{model}`. Кейсов — {len(cases)}. Повторов на кейс — {repeats}.",
        f"Статус — {'завершён' if complete else 'идёт'}. Выполнено {total['completed']} из {total['planned']} прогонов.", "",
        "Каждый прогон начинается с новой сессии и свежей базы SQLite. Проверка сравнивает",
        "ответ, результат инструмента и изменения в SQLite. Успех требует прохождения всех реплик кейса.", "",
        "| Группа | Завершено | Успешно | Доля успехов | Среднее время, с | Учтённые токены | Запросы без usage |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, result in [(groups[key], value) for key, value in summary["groups"].items()] + [("Всего", total)]:
        rate = f"{result['success_rate']:.1%}" if result["completed"] else "—"
        mean = result["mean_seconds"] if result["completed"] else "—"
        lines.append(
            f"| {name} | {result['completed']}/{result['planned']} | {result['passed']} | "
            f"{rate} | {mean} | {result['known_tokens']} | {result['usage_missing']} |"
        )
    if baseline:
        refund = summary["groups"]["refund"]
        lines.extend([
            "", "## Сравнение с исходным прогоном", "",
            f"Исходный результат по возвратам — {baseline['passed']}/{baseline['completed']} "
            f"({baseline['success_rate']:.1%}).",
        ])
        if complete:
            delta = (refund["success_rate"] - baseline["success_rate"]) * 100
            lines.append(
                f"Новый результат — {refund['passed']}/{refund['completed']} "
                f"({refund['success_rate']:.1%}). Изменение — {delta:+.1f} п.п."
            )
        else:
            lines.append("Итоговое сравнение появится по завершении всех повторов.")
    lines.extend(["", "Доли и среднее время считаются по завершённым прогонам. Токены берутся из usage API.", "",
                  "## Примеры ошибок", ""])
    failures = [row for row in rows if not row["passed"]]
    for failure in failures[:5]:
        turn = failure["turns"][-1]
        lines.extend([
            f"### {failure['case']}, повтор {failure['repeat']}", "",
            f"- Запрос — {turn['input']}",
            f"- Ответ — {' '.join(turn['answer'].split()) or 'ответ отсутствует'}",
            f"- Проверка — {', '.join(turn['errors'])}", "",
        ])
    if not failures:
        lines.extend(["На завершённых прогонах ошибок пока не зафиксировано.", ""])
    (output / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Eval агента магазина курсов")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=ROOT / "eval" / "results")
    parser.add_argument("--case", action="append", help="Запустить только указанный ID кейса")
    parser.add_argument("--cases-file", type=Path, default=CASES_FILE)
    parser.add_argument("--group", choices=GROUP_NAMES)
    parser.add_argument("--baseline", type=Path, help="Сводка исходного прогона для сравнения возвратов")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats должен быть больше нуля")
    if args.baseline and args.group != "refund":
        parser.error("--baseline используется с --group refund")

    settings = {
        "base_url": os.environ.get("LLM_BASE_URL", "").strip(),
        "api_key": os.environ.get("LLM_API_KEY", "").strip(),
        "model": os.environ.get("LLM_MODEL", "").strip(),
        "prompt_suffix": os.environ.get("LLM_PROMPT_SUFFIX", "").strip(),
    }
    if not all(settings[key] for key in ("base_url", "api_key", "model")):
        parser.error("Нужны LLM_BASE_URL, LLM_MODEL и LLM_API_KEY")

    cases = json.loads(args.cases_file.read_text(encoding="utf-8"))
    if args.group:
        cases = [case for case in cases if case["group"] == args.group]
    if args.case:
        known_ids = {case["id"] for case in cases}
        if set(args.case) - known_ids:
            parser.error("--case содержит неизвестный ID")
        cases = [case for case in cases if case["id"] in args.case]
    base = DUMP_FILE.read_text(encoding="utf-8-sig")
    baseline = (
        json.loads(args.baseline.read_text(encoding="utf-8"))["groups"]["refund"]
        if args.baseline else None
    )
    args.output.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output / "manifest.json"
    manifest = {
        "model": settings["model"],
        "base_url": settings["base_url"],
        "prompt_suffix": settings["prompt_suffix"],
        "repeats": args.repeats,
        "baseline": baseline,
        "cases": [case["id"] for case in cases],
        "sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (args.cases_file, DUMP_FILE, ROOT / "agent.py", ROOT / "shop.py", Path(__file__))
        },
    }
    if manifest_path.exists():
        if json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
            parser.error("Параметры или код отличаются от предыдущего запуска. Укажите другой --output.")
    else:
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    runs_path = args.output / "runs.jsonl"
    rows = (
        [json.loads(line) for line in runs_path.read_text(encoding="utf-8").splitlines() if line]
        if runs_path.exists() else []
    )
    seen = {(row["case"], row["repeat"]) for row in rows}
    save_results(args.output, rows, cases, args.repeats, settings["model"], baseline)
    with runs_path.open("a", encoding="utf-8") as file:
        for repeat in range(1, args.repeats + 1):
            for case in cases:
                if (case["id"], repeat) in seen:
                    continue
                print(f"[{len(rows) + 1}/{len(cases) * args.repeats}] {case['id']}, повтор {repeat}", flush=True)
                row = run_case(case, repeat, base, settings)
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
                file.flush()
                rows.append(row)
                save_results(args.output, rows, cases, args.repeats, settings["model"], baseline)
                print(f"{'PASS' if row['passed'] else 'FAIL'}, {row['seconds']} с, "
                      f"{row['known_tokens']} учтённых токенов", flush=True)


if __name__ == "__main__":
    main()
