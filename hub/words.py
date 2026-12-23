"""Words that depend on what stands beside them."""


def many(number, one, more):
    """`one` after 1, `more` after every other number, also when the number is text such as 1,200."""
    return one if str(number).replace(",", "") == "1" else more


def upper(text):
    """With a capital, to begin a sentence."""
    return text[:1].upper()+text[1:]
