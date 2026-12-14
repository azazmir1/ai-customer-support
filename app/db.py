import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import settings


def connect() -> psycopg.Connection:
    return psycopg.connect(settings.database_url, autocommit=True, row_factory=dict_row)


CLAIM_TIMEOUT = "10 minutes"


def start_event(gmail_message_id: str) -> dict | None:
    """Claim a message. Returns None when it is already handled or still in progress.

        A failed event can be claimed again after a backoff of 1, 4, 16, 64 minutes, so a
    short outage is retried quickly and a long one is not hammered. A 'processing'
    event can be claimed again once its claim is older than CLAIM_TIMEOUT: the worker
    that claimed it crashed.
    """
    with connect() as conn:
        return conn.execute(
            """
            insert into events (gmail_message_id) values (%s)
            on conflict (gmail_message_id) do update
              set attempts = events.attempts + 1, status = 'processing',
                  error = null, claimed_at = now()
                            where (events.status = 'failed'
                     and events.claimed_at
                         < now() - interval '1 minute' * power(4, events.attempts - 1))
                 or (events.status = 'processing'
                     and events.claimed_at < now() - %s::interval)
                     returning id, attempts, reply_gmail_id, result
            """,
            (gmail_message_id, CLAIM_TIMEOUT),
        ).fetchone()
        
def event_status(gmail_message_id: str) -> str | None:
    """The current status of a message's event, or None if it was never seen."""
    with connect() as conn:
        row = conn.execute(
            "select status from events where gmail_message_id = %s", (gmail_message_id,)
        ).fetchone()
        return row["status"] if row else None


def finish_event(event_id: int, status: str, result: dict) -> None:
    with connect() as conn:
        conn.execute(
            "update events set status = %s, result = %s, processed_at = now() where id = %s",
            (status, Jsonb(result), event_id),
        )


def fail_event(event_id: int, error: str) -> None:
    with connect() as conn:
        conn.execute(
            "update events set status = 'failed', error = %s where id = %s",
            (error, event_id),
        )

def release_event(event_id: int, error: str) -> None:
    """Give the claim back without using up an attempt.

    Used when the failure was an outage (the AI was down), not a problem with this
    email: it is retried once the outage is over, however long that takes.
    """
    with connect() as conn:
        conn.execute(
            "update events set status = 'failed', error = %s, attempts = attempts - 1"
            " where id = %s",
            (error, event_id),
        )


def record_reply(event_id: int, reply_gmail_id: str, decision: dict) -> None:
    """Checkpoint: the reply for this event was sent. A retry must not send it again."""
    with connect() as conn:
        conn.execute(
            "update events set reply_gmail_id = %s, result = %s where id = %s",
            (reply_gmail_id, Jsonb(decision), event_id),
        )


def upsert_ticket(gmail_thread_id: str, customer_email: str, subject: str) -> int:
    with connect() as conn:
        row = conn.execute(
            """
            insert into tickets (gmail_thread_id, customer_email, subject)
            values (%s, %s, %s)
            on conflict (gmail_thread_id) do update set updated_at = now()
            returning id
            """,
            (gmail_thread_id, customer_email, subject),
        ).fetchone()
        return row["id"]


def update_ticket(
    ticket_id: int, status: str, category: str | None = None, proposed_action: str | None = None
) -> None:
    with connect() as conn:
        conn.execute(
            """
            update tickets
            set status = %s, category = coalesce(%s, category),
                proposed_action = %s, updated_at = now()
            where id = %s
            """,
            (status, category, proposed_action, ticket_id),
        )


def save_message(
    ticket_id: int, gmail_message_id: str, direction: str, from_address: str, body: str
) -> None:
    with connect() as conn:
        conn.execute(
            """
            insert into messages (ticket_id, gmail_message_id, direction, from_address, body)
            values (%s, %s, %s, %s, %s)
            on conflict (gmail_message_id) do nothing
            """,
            (ticket_id, gmail_message_id, direction, from_address, body),
        )


def list_sections() -> list[str]:
    with connect() as conn:
        rows = conn.execute("select distinct section from knowledge_base order by section").fetchall()
        return [row["section"] for row in rows]


def get_section(section: str) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select title, content from knowledge_base where section = %s order by id",
            (section,),
        ).fetchall()


def list_events(limit: int = 100) -> list[dict]:
    with connect() as conn:
        return conn.execute("select * from events order by id desc limit %s", (limit,)).fetchall()


def list_tickets(limit: int = 100) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select * from tickets order by updated_at desc limit %s", (limit,)
        ).fetchall()


def list_messages(ticket_id: int) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select * from messages where ticket_id = %s order by id", (ticket_id,)
        ).fetchall()


def list_knowledge_base() -> list[dict]:
    with connect() as conn:
        return conn.execute("select * from knowledge_base order by section, id").fetchall()


def update_knowledge_base_entry(entry_id: int, title: str, content: str) -> dict | None:
    with connect() as conn:
        return conn.execute(
            """
            update knowledge_base set title = %s, content = %s, updated_at = now()
            where id = %s returning *
            """,
            (title, content, entry_id),
        ).fetchone()