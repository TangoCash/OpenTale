"""Splitting long inputs so each model request fits into the context window."""

from typing import List, Sequence, Tuple


def batch_chapters(sizes: Sequence[Tuple[int, int]], budget: int, overlap: bool = True) -> List[List[int]]:
    """Group consecutive chapters into batches whose token sizes add up to at most `budget`.

    sizes: [(chapter_number, tokens), ...] in reading order.
    overlap: start each batch with the last chapter of the previous one (when it fits),
             so issues at batch borders are not missed.
    A chapter larger than the budget gets a batch of its own.
    Returns [] for no chapters, or one batch with everything when budget <= 0.
    """
    sizes = [(n, max(0, int(t))) for n, t in sizes]
    if not sizes:
        return []
    if budget <= 0 or sum(t for _, t in sizes) <= budget:
        return [[n for n, _ in sizes]]

    batches: List[List[int]] = []
    current: List[Tuple[int, int]] = []
    total = 0
    i = 0
    while i < len(sizes):
        number, tokens = sizes[i]
        if current and total + tokens > budget:
            batches.append([n for n, _ in current])
            last = current[-1]
            current, total = [], 0
            if overlap and last[1] + tokens <= budget and len(batches[-1]) > 1:
                current, total = [last], last[1]
            continue
        current.append((number, tokens))
        total += tokens
        i += 1
    if current:
        batches.append([n for n, _ in current])
    return batches


def take_within(sizes: Sequence[Tuple[int, int]], budget: int) -> List[int]:
    """The leading chapters whose sizes fit into `budget` (at least one)."""
    chosen, total = [], 0
    for number, tokens in sizes:
        if chosen and budget > 0 and total + tokens > budget:
            break
        chosen.append(number)
        total += tokens
    return chosen
