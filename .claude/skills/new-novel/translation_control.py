"""Preview or explicitly pause/resume one bounded translation run. Never called by a workup."""

import json
from workup import Workup, load, parser, require
import t9_client


def resume_options(book_id, previous, rows):
    require(
        previous["book_id"] == book_id and previous.get("auto_process"), "Wrong run"
    )
    first = previous["chapter_number"] + 1
    remaining = previous["auto_remaining"]
    require(type(remaining) is int and remaining > 0, "Expected a bounded run")
    require(
        rows == [(n, "queued", None) for n in range(first, first + remaining)],
        "Remaining range changed, busy, missing or retranslation",
    )
    return dict(
        previous["run_options"], book_id=book_id, max_chapters=remaining, queue=False
    )


def main():
    cli = parser(__doc__, write=True)
    cli.add_argument("action", choices=("pause", "resume"))
    cli.add_argument(
        "--job",
        required=True,
        help="exact job ID, also used for the saved pause record",
    )
    args = cli.parse_args()
    require(
        args.job and all(ch.isalnum() or ch in "-_" for ch in args.job),
        "Invalid job ID",
    )
    w = Workup(args)
    path = w.path / f"paused-{args.job}.json"
    with t9_client.client(timeout=60) as api:

        def current():
            jobs = api.get("/api/translate/status").raise_for_status().json()["jobs"]
            return jobs.get(str(w.id)) or {}

        job = current()
        if args.action == "pause":
            require(
                job.get("book_id") == w.id
                and str(job.get("job_id")) == args.job
                and job.get("is_running")
                and job.get("auto_process")
                and job.get("run_options") is not None
                and type(job.get("auto_remaining")) is int
                and job["auto_remaining"] > 0,
                "No matching bounded run",
            )
            print(
                "Pause after", job["chapter_number"], "remaining", job["auto_remaining"]
            )
            if args.apply:
                w.path.mkdir(parents=True, exist_ok=True)
                with path.open("x") as out:
                    json.dump(job, out)
                r = (
                    api.post(
                        "/api/queue/stop-auto",
                        json=dict(job_id=job["job_id"], book_id=w.id),
                    )
                    .raise_for_status()
                    .json()
                )
                require(
                    r.get("stopped") == [w.id],
                    "Pause failed. Inspect the job before retrying.",
                )
                print(
                    "Stop requested. Wait for the current chapter to finish before repairing."
                )
            return
        previous = load(path)
        require(
            str(previous["job_id"]) == args.job and not job.get("is_running"),
            "Job changed or still running",
        )
        with w.db._conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT chapter_number,status,retranslation_reason FROM queue WHERE book_id=? "
                "ORDER BY position LIMIT ?",
                (w.id, previous["auto_remaining"]),
            )
            rows = [tuple(row) for row in cur.fetchall()]
        options = resume_options(w.id, previous, rows)
        print("Resume", rows[0][0], "through", rows[-1][0])
        if args.apply:
            require(not current().get("is_running"), "Another job started")
            api.post("/api/queue/process-next", json=options).raise_for_status()
            live = current()
            require(
                live.get("is_running")
                and live["chapter_number"] + live["auto_remaining"] == rows[-1][0],
                "Check live run before retrying",
            )
            path.rename(path.with_suffix(".resumed.json"))


if __name__ == "__main__":
    main()
