"""What decides which moment a new chat opens on."""

from datetime import timedelta

from app.constants.cache import FIVE_MINUTES_TTL

#: How near an event or a reminder is before it is the thing on the user's mind.
EVENT_SOON = timedelta(minutes=30)
REMINDER_SOON = timedelta(hours=1)
#: A longer event marks a day, like "Working from Lisbon"; nobody is in a meeting for it.
LONGEST_MEETING = timedelta(hours=4)

#: The calendar is asked at most this often, and far enough ahead to answer until it is asked again.
CALENDAR_CACHE_KEY = "moment:calendar:{user_id}"
CALENDAR_CACHE_TTL = FIVE_MINUTES_TTL
CALENDAR_REACH = EVENT_SOON + timedelta(seconds=CALENDAR_CACHE_TTL)

#: More waiting mail than this reads the same to the user.
MOST_MAIL_COUNTED = 50
#: Between who wrote and what about, in the title the Inbox desk gives a thread's todo.
MAIL_TITLE_SEPARATOR = " · "
