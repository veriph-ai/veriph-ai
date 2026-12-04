"""`veriph-ai token`: save the CourtListener token at a hidden prompt (addendum W-TOKEN v3, K1).

The token is typed by the user into their own terminal, so no assistant that runs commands
for them sees it. With stdin not a terminal the command refuses and writes nothing (ruling A):
a piped token would pass through an assistant's tool call. No option prints the token.
"""

from __future__ import annotations

import getpass
import sys

from beacon import user_settings as us

PROMPT = "CourtListener token: "
NOT_A_TERMINAL = ("veriph-ai token reads the token from your keyboard only; run it in a "
                  "terminal window of your own.")
SAVED = "Saved. veriph-ai will use this token for lookups."
ASK = "Turn on lookups now? Citations you check will be sent to CourtListener. [y/N] "
ON = "Lookups are on."
OFF = "Lookups are off. Turn them on later with: veriph-ai token --lookups on"
REMOVED = "Removed."
NO_TOKEN = "No saved token."
BAD_TOKEN = "That is not a token: it is empty or has a space inside it. Nothing was saved."


def add_parser(sub) -> None:
    p = sub.add_parser("token", help="save your CourtListener token at a hidden prompt")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--lookups", choices=("on", "off"),
                   help="turn CourtListener lookups on or off, without asking for the token")
    g.add_argument("--remove", action="store_true", help="delete the saved token")
    g.add_argument("--status", action="store_true",
                   help="say where the token in use comes from (never the token)")


def _say_lookups(on: bool) -> None:
    print(ON if on else OFF)


def run(args) -> int:
    # --status and --remove read no token from the user, so they run anywhere: an
    # assistant following the install prompt may run --status to see whether the user
    # finished the step. Neither prints any part of the token. Only reading the token
    # and --lookups need a terminal (W-TOKEN v4, K1).
    if args.remove:
        print(REMOVED if us.remove_token() else NO_TOKEN)
        return 0
    if args.status:
        t = us.resolve_token()
        print(f"{us.TOKEN_ENV}: {'set ' + us.token_sentence(t) if t.source else us.token_sentence(t)}")
        print(us.lookups_sentence())
        return 0
    if not us.stdin_is_terminal():
        print(NOT_A_TERMINAL, file=sys.stderr)
        return 2
    try:
        if args.lookups is not None:
            on = args.lookups == "on"
            us.save_lookups(on)
            _say_lookups(on)
            return 0
        try:
            value = getpass.getpass(PROMPT)
        except EOFError:
            value = ""
        value = value.strip()
        if not value or any(c.isspace() for c in value):
            print(BAD_TOKEN, file=sys.stderr)
            return 2
        path = us.save_token(value)
        del value
        print(SAVED)
        print(f"Token file: {path}")
        try:
            answer = input(ASK)
        except EOFError:
            answer = ""
        on = answer.strip().lower() in ("y", "yes")
        us.save_lookups(on)
        _say_lookups(on)
        return 0
    except us.SettingsNotPrivate:
        print(us.ACL_REFUSAL, file=sys.stderr)
        return 1
