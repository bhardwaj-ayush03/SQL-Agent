import re


def tokens(value):
    return set(re.findall(r"[^\W_]+", str(value).casefold()))


class ColumnStore:
    """Rank column names and sample values without loading a local model."""

    def build(self, column_cards):
        self.cards = column_cards

    def __init__(self):
        self.cards = []

    def search(self, question, top_k=5):
        words = tokens(question)

        def score(card):
            names = tokens(card["column"])
            samples = tokens(" ".join(map(str, card["sample_values"])))
            return 3 * len(words & names) + len(words & samples)

        return sorted(self.cards, key=score, reverse=True)[:top_k]
