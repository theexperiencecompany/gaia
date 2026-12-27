"""The files an ask carries: how much of each is read to show it, and which can be left out."""

from typing import Final

#: No mail takes a larger one, and none is read into memory to be shown.
ASK_FILE_MAX_BYTES: Final = 25 * 1024 * 1024
#: The first words of a file on its card.
GLANCE_MAX_CHARS: Final = 500
#: As much of a table as its card has room for, and as much of it as is read for that.
GLANCE_ROWS: Final = 8
GLANCE_READ_CHARS: Final = 20_000
#: A document that takes longer to read is shown by its name alone.
GLANCE_READ_SECONDS: Final = 10.0
#: Of what is written in one file, as much as GAIA reads to answer what the user asks about it.
FILE_WORDS_MAX_CHARS: Final = 12_000
#: The files of one ask read for that; the others are known by name.
FILES_READ_TO_ANSWER: Final = 6
#: The box, in pixels, a page or an image is fitted into to be looked at.
PICTURE_BOX: Final = (1100, 1600)
PICTURE_QUALITY: Final = 80
#: The pages of a document shown in place; the rest is read in the file itself.
PAGES_AT_ONCE: Final = 20
#: Where in a conversation's workspace a file only a link led to is kept until the user answered.
KEPT_FILES_DIRNAME: Final = "to-send"
#: What an image GAIA made is called, for it has no name of its own.
MADE_IMAGE_NAME: Final = "Image.png"
#: What sets the id of a file GAIA made apart from one a call sends.
MADE_FILE_MARK: Final = "made"
#: Enough of a hash to tell the files of one call apart.
FILE_ID_CHARS: Final = 12
#: What a file is called that came without a name.
NAMELESS_FILE: Final = "file"
#: Outlook answers no more than four requests at once for one mailbox:
#: https://learn.microsoft.com/en-us/graph/throttling-limits#outlook-service-limits
FILES_READ_AT_ONCE: Final = 4
