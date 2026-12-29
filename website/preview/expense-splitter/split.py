def split(total, people):
    if people < 1:
        raise ValueError('people must be at least 1')
    cents = round(total * 100)
    base, extra = divmod(cents, people)
    return [(base + (i < extra)) / 100 for i in range(people)]
# rounds down
