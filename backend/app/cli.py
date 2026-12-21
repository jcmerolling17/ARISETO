"""Command line tasks.

Create the first cooperative administrator (run from backend/ with the venv active):

    python -m app.cli create-admin --first-name Maria --last-name Santos \
        --mobile-no +639171234567 --municipality "San Jose"

The password is asked for twice and never echoed.

Load the barangays, crop varieties and calendar templates in app/seeds/ (safe to run
again):

    python -m app.cli seed

Fetch OpenWeatherMap once for every farm, or for one farm (needs OPENWEATHERMAP_API_KEY):

    python -m app.cli fetch-weather [--farm-id 3]

Run the weather scheduler as its own process: every farm now, then every 3 hours, until
Ctrl+C. Never start it inside the API server.

    python -m app.cli weather-scheduler

Run the weather alert rules on the stored forecast, without fetching (every farm, or one):

    python -m app.cli evaluate-alerts [--farm-id 3]

Generate the crop calendar of planned or active cycles created before Phase 7 that have no
tasks (never duplicates):

    python -m app.cli generate-calendar [--cycle-id 21]

Send the task reminders that are due now, as the scheduler does every 15 minutes:

    python -m app.cli send-reminders

Load the disease knowledge base from the team's two CSV files, in one transaction (diseases
are added or updated by model_class_label and their treatment steps replaced; any bad row
rejects both files). --dry-run checks and counts without saving:

    python -m app.cli import-diseases diseases.csv treatments.csv [--dry-run]

Report whether the disease model loads (DISEASE_* settings in .env), how many labels it has,
and which labels have no DISEASE row:

    python -m app.cli check-model

Load the chatbot intents from the team's intents.csv, in one transaction (added or updated by
intent_tag; rows not in the file stay; any bad row rejects the file). --dry-run checks only:

    python -m app.cli import-intents intents.csv [--dry-run]

Train the chatbot's intent model from examples.csv on this machine (needs TensorFlow:
pip install -e ".[ml]"), and write intent_model.keras and labels.json to a folder:

    python -m app.cli train-intents examples.csv --out models/chatbot

Report whether the chatbot model loads (CHATBOT_* settings in .env), its labels, and which
labels have no active CHAT_INTENT row:

    python -m app.cli check-chatbot

Export the anonymized past-harvest training dataset for the yield model (Phase 22): one CSV
row per past harvest with its barangay and municipality, and no names, mobile numbers,
member numbers, farm or field names, notes or database IDs. It only reads the database:

    python -m app.cli export-past-harvests past_harvests.csv
"""

import argparse
import csv
import getpass
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.core.errors import AppError
from app.core.seasons import PHILIPPINE_TIME
from app.db.session import SessionLocal
from app.schemas.admin import AdminCreate
from app.services import (
    alert_service,
    auth_service,
    calendar_service,
    chat_model,
    disease_model,
    disease_service,
    intent_service,
    intent_training,
    past_harvest_service,
    reminder_service,
    seed_service,
    weather_fetch_service,
    weather_scheduler,
)

LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"


class PhilippineTimeFormatter(logging.Formatter):
    """Log times in Philippine time, whatever the server's time zone."""

    def converter(self, seconds: float | None) -> time.struct_time:
        return datetime.fromtimestamp(seconds or 0, PHILIPPINE_TIME).timetuple()


def _log_to_console(level: int) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(PhilippineTimeFormatter(LOG_FORMAT))
    logging.basicConfig(level=level, handlers=[handler])


def _create_admin(args: argparse.Namespace) -> int:
    password = getpass.getpass("Password (8+ characters): ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1

    try:
        data = AdminCreate(
            first_name=args.first_name,
            last_name=args.last_name,
            mobile_no=args.mobile_no,
            email=args.email,
            password=password,
            municipality=args.municipality,
        )
    except ValidationError as exc:
        for error in exc.errors():
            field = ".".join(str(part) for part in error["loc"])
            print(f"{field}: {error['msg']}", file=sys.stderr)
        return 1

    with SessionLocal() as db:
        try:
            user = auth_service.create_admin(db, **data.model_dump())
        except AppError as exc:
            print(f"Not created: {exc.code}", file=sys.stderr)
            return 1

    print(f"Created coop_admin user_id={user.user_id} ({user.mobile_no}), status active.")
    return 0


def _seed(_args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        try:
            results = seed_service.seed_all(db)
        except seed_service.SeedFileError as exc:
            print(f"Nothing loaded: {exc}", file=sys.stderr)
            return 1
        barangays = seed_service.barangay_counts(db)
        varieties = seed_service.variety_counts(db)
        templates = seed_service.template_counts(db)

    for name, result in results.items():
        print(f"{name}: {result.added} added, {result.updated} updated")
    print(f"Barangays per municipality ({sum(barangays.values())} in total):")
    for municipality, count in barangays.items():
        print(f"  {municipality}: {count}")
    print(f"Varieties per crop ({sum(varieties.values())} in total):")
    for crop, count in varieties.items():
        print(f"  {crop}: {count}")
    print(f"Calendar template tasks per crop ({sum(templates.values())} in total):")
    for crop, count in templates.items():
        print(f"  {crop}: {count}")
    return 0


def _fetch_weather(args: argparse.Namespace) -> int:
    # Failed farms are logged by reason only; the key is never printed or logged.
    _log_to_console(logging.WARNING)
    farm_ids = None if args.farm_id is None else [args.farm_id]
    summary = weather_fetch_service.fetch_farms(farm_ids)

    if args.farm_id is not None and not summary.succeeded and not summary.failed:
        print(f"Farm {args.farm_id} not found.", file=sys.stderr)
        return 1
    if "missing_key" in summary.failed.values():
        print("OPENWEATHERMAP_API_KEY is not set in .env; nothing was fetched.", file=sys.stderr)
    print(
        f"Weather fetched: {len(summary.succeeded)} farms succeeded, {len(summary.failed)} failed."
    )
    return 1 if summary.failed else 0


def _weather_scheduler(_args: argparse.Namespace) -> int:
    _log_to_console(logging.INFO)
    # One line per run from app.weather; APScheduler's own per-job lines only on problems.
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    weather_scheduler.run_forever()
    return 0


def _evaluate_alerts(args: argparse.Namespace) -> int:
    _log_to_console(logging.WARNING)
    farm_ids = None if args.farm_id is None else [args.farm_id]
    summary = alert_service.evaluate_farms(farm_ids)

    if args.farm_id is not None and not summary.issued and not summary.failed:
        print(f"Farm {args.farm_id} not found.", file=sys.stderr)
        return 1
    print(
        f"Alerts issued: {sum(summary.issued.values())} for {len(summary.issued)} farms "
        f"evaluated, {len(summary.failed)} failed."
    )
    return 1 if summary.failed else 0


def _generate_calendar(args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        summary = calendar_service.generate_missing(db, args.cycle_id)
    if summary is None:
        print(f"Cycle {args.cycle_id} not found.", file=sys.stderr)
        return 1
    print(
        f"Calendar generated: {sum(summary.generated.values())} tasks for "
        f"{len(summary.generated)} cycles; {len(summary.skipped)} skipped "
        "(already with tasks, harvested, or failed)."
    )
    return 0


def _send_reminders(_args: argparse.Namespace) -> int:
    _log_to_console(logging.WARNING)
    with SessionLocal() as db:
        summary = reminder_service.send_due(db)
    print(f"Reminders sent: {summary.tasks} tasks, {summary.notifications} notifications.")
    return 0


def _import_diseases(args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        try:
            result = disease_service.import_files(
                db, Path(args.diseases_csv), Path(args.treatments_csv), dry_run=args.dry_run
            )
        except disease_service.ImportFileError as exc:
            print("Nothing imported:", file=sys.stderr)
            for error in exc.errors:
                print(f"  {error}", file=sys.stderr)
            return 1
    prefix = "Dry run, nothing saved: would import" if args.dry_run else "Imported"
    print(
        f"{prefix} {result.added + result.updated} diseases ({result.added} added, "
        f"{result.updated} updated) with {result.steps} treatment steps."
    )
    return 0


def _export_past_harvests(args: argparse.Namespace) -> int:
    out = Path(args.out_csv)
    with SessionLocal() as db:
        rows = past_harvest_service.export_rows(db)
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=past_harvest_service.EXPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Exported {len(rows)} past harvests to {out}.")
    return 0


def _check_model(_args: argparse.Namespace) -> int:
    status = disease_model.load()
    if status.predictor is None:
        print(f"Model not loaded: {status.reason}")
    else:
        print(
            f"Model loaded: version {status.predictor.version}, "
            f"threshold {status.predictor.threshold:g}."
        )
    if status.labels is None:
        return 1

    print(f"Labels: {len(status.labels)}.")
    healthy = [label for label in status.labels if label.endswith("_healthy")]
    with SessionLocal() as db:
        known = disease_service.known_labels(db)
    missing = [label for label in status.labels if label not in known and label not in healthy]
    print(f"Healthy classes: {', '.join(healthy) or 'none'}.")
    if missing:
        print(f"Labels with no DISEASE row ({len(missing)}; scanned as unrecognized):")
        for label in missing:
            print(f"  {label}")
    else:
        print("Every disease label has a DISEASE row.")
    return 0 if status.predictor is not None else 1


def _import_intents(args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        try:
            result = intent_service.import_intents(db, Path(args.intents_csv), dry_run=args.dry_run)
        except intent_service.ImportFileError as exc:
            print("Nothing imported:", file=sys.stderr)
            for error in exc.errors:
                print(f"  {error}", file=sys.stderr)
            return 1
    prefix = "Dry run, nothing saved: would import" if args.dry_run else "Imported"
    print(
        f"{prefix} {result.added + result.updated} intents "
        f"({result.added} added, {result.updated} updated)."
    )
    return 0


def _confidence_range(values: tuple[float, float] | None) -> str:
    return "none" if values is None else f"{values[0]:.4f} to {values[1]:.4f}"


def _train_intents(args: argparse.Namespace) -> int:
    print("Training the intent model; this takes about a minute...")
    try:
        report = intent_training.train(Path(args.examples_csv), Path(args.out))
    except intent_service.ImportFileError as exc:
        print("Not trained:", file=sys.stderr)
        for error in exc.errors:
            print(f"  {error}", file=sys.stderr)
        return 1
    except intent_training.TensorFlowMissing:
        print(
            'TensorFlow is not installed. Install it with: pip install -e ".[ml]" (in backend)',
            file=sys.stderr,
        )
        return 1

    print(
        f"Intents: {len(report.labels)}; examples: {report.train_count} for training, "
        f"{report.test_count} held out."
    )
    print(f"Held-out accuracy: {report.accuracy:.1%}")
    print(f"Confidence of right answers: {_confidence_range(report.right_confidence)}")
    print(f"Confidence of wrong answers: {_confidence_range(report.wrong_confidence)}")
    for text, expected, predicted, confidence in report.mistakes:
        print(f"  wrong: {text!r} is {expected}, got {predicted} ({confidence:.4f})")
    print(f"Saved {report.model_path} and {report.labels_path}.")
    print("Set CHATBOT_MODEL_PATH and CHATBOT_LABELS_PATH in .env to use them.")
    return 0


def _check_chatbot(_args: argparse.Namespace) -> int:
    status = chat_model.load()
    if status.predictor is None:
        print(f"Model not loaded: {status.reason}")
    else:
        print(
            f"Model loaded: version {status.predictor.version}, "
            f"threshold {status.predictor.threshold:g}."
        )
    if status.labels is None:
        return 1

    print(f"Labels ({len(status.labels)}): {', '.join(status.labels)}")
    with SessionLocal() as db:
        active = intent_service.active_tags(db)
    missing = [label for label in status.labels if label not in active]
    if missing:
        print(
            f"Labels with no active CHAT_INTENT row ({len(missing)}; answered with the fallback):"
        )
        for label in missing:
            print(f"  {label}")
    else:
        print("Every label has an active CHAT_INTENT row.")
    return 0 if status.predictor is not None else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    create_admin = commands.add_parser("create-admin", help="Create an active coop_admin account")
    create_admin.add_argument("--first-name", required=True)
    create_admin.add_argument("--last-name", required=True)
    create_admin.add_argument("--mobile-no", required=True, help="+639XXXXXXXXX")
    create_admin.add_argument("--municipality", required=True)
    create_admin.add_argument("--email")
    create_admin.set_defaults(handler=_create_admin)

    seed = commands.add_parser(
        "seed", help="Load the barangays, crop varieties and calendar templates"
    )
    seed.set_defaults(handler=_seed)

    fetch_weather = commands.add_parser(
        "fetch-weather", help="Fetch OpenWeatherMap once and save it in weather_log"
    )
    fetch_weather.add_argument("--farm-id", type=int, help="Only this farm (default: all)")
    fetch_weather.set_defaults(handler=_fetch_weather)

    scheduler = commands.add_parser(
        "weather-scheduler", help="Fetch every farm now and then every 3 hours (own process)"
    )
    scheduler.set_defaults(handler=_weather_scheduler)

    evaluate_alerts = commands.add_parser(
        "evaluate-alerts", help="Run the weather alert rules on the stored forecast"
    )
    evaluate_alerts.add_argument("--farm-id", type=int, help="Only this farm (default: all)")
    evaluate_alerts.set_defaults(handler=_evaluate_alerts)

    generate = commands.add_parser(
        "generate-calendar", help="Generate tasks for planned or active cycles that have none"
    )
    generate.add_argument("--cycle-id", type=int, help="Only this cycle (default: all)")
    generate.set_defaults(handler=_generate_calendar)

    reminders = commands.add_parser("send-reminders", help="Send the task reminders due now")
    reminders.set_defaults(handler=_send_reminders)

    import_diseases = commands.add_parser(
        "import-diseases", help="Load the disease knowledge base from the team's CSV files"
    )
    import_diseases.add_argument("diseases_csv")
    import_diseases.add_argument("treatments_csv")
    import_diseases.add_argument(
        "--dry-run", action="store_true", help="Check and count only; save nothing"
    )
    import_diseases.set_defaults(handler=_import_diseases)

    check_model = commands.add_parser(
        "check-model", help="Report whether the disease model loads and which labels lack a row"
    )
    check_model.set_defaults(handler=_check_model)

    import_intents = commands.add_parser(
        "import-intents", help="Load the chatbot intents from the team's intents.csv"
    )
    import_intents.add_argument("intents_csv")
    import_intents.add_argument(
        "--dry-run", action="store_true", help="Check and count only; save nothing"
    )
    import_intents.set_defaults(handler=_import_intents)

    train_intents = commands.add_parser(
        "train-intents", help="Train the chatbot's intent model from examples.csv (offline)"
    )
    train_intents.add_argument("examples_csv")
    train_intents.add_argument("--out", required=True, help="Folder for the model and labels")
    train_intents.set_defaults(handler=_train_intents)

    check_chatbot = commands.add_parser(
        "check-chatbot", help="Report whether the chatbot model loads and which labels lack a row"
    )
    check_chatbot.set_defaults(handler=_check_chatbot)

    export_past = commands.add_parser(
        "export-past-harvests",
        help="Write the anonymized past-harvest training dataset to a CSV file (read-only)",
    )
    export_past.add_argument("out_csv")
    export_past.set_defaults(handler=_export_past_harvests)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
