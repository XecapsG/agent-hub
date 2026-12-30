"""Short terminal errors, also usable before setup has read any settings."""
import argparse


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Rejected words may be part of a private note. Even a list of choices can
        # be longer than the whole notice, so leave the list in the command help.
        if message.startswith(("unrecognized arguments:", "ambiguous option:")):
            message = "Unexpected words or options"
        elif message.startswith("argument "):
            field, _, reason = message.partition(": ")
            if not reason.startswith("expected "):
                message = field + (" needs a whole number" if reason.startswith("invalid int value") else " has an invalid value")
        elif message.startswith("the following arguments are required: "):
            message = "Missing " + message.split(": ", 1)[1]
        hint = f"Nothing ran. See bin/{self.prog} --help."
        if len(message)+len(hint)+2 >= 140 or not message.isprintable():
            message = "Invalid command"
        self.exit(2, f"{message}. {hint}\n")
