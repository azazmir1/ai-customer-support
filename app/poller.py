import logging
import time
import urllib.request


from app.config import settings
from app.gmail import Gmail
from app.pipeline import OUTAGE_ERRORS, handle_message

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("poller")

MAX_PAUSE_SECONDS = 15 * 60  # 15 minutes   


def poll_once() -> int:
    gmail = Gmail()
    message_ids = gmail.list_new_message_ids()
    for message_id in message_ids:
        try:
            handle_message(gmail, message_id)
            
        except OUTAGE_ERRORS:
            # AI is down: all the other emails will fail anyways, better to stop till thats fixed.
            
            raise
        except Exception:
            # One bad email must not stop the loop.
            logger.exception("Failed to process %s", message_id)
    return len(message_ids)

def send_heartbeat() -> None:
    """Tell Healthchecks.io the poller works. If the beeps stop, it emails us."""
    if not settings.healthcheck_url:
        return
    try:
        urllib.request.urlopen(settings.healthcheck_url, timeout=10)
    except Exception:
        # A failed beep must never stop the bot.
        logger.warning("Heartbeat failed", exc_info=True)


def main() -> None:
    logger.info("Polling every %s seconds", settings.poll_interval_seconds)
    pause = settings.poll_interval_seconds

    while True:
        try:
            count = poll_once()
            if count:
                logger.info("Handled %s new messages", count)
            pause = settings.poll_interval_seconds  # The AI works: back to normal.
            send_heartbeat()

        except OUTAGE_ERRORS as error:
            pause = min(pause * 2, MAX_PAUSE_SECONDS)
            logger.warning("AI unavailable (%s). Next try in %s seconds", error, pause)
        except Exception:
            logger.exception("Poll failed")
        time.sleep(pause)
        
if __name__ == "__main__":
    main()