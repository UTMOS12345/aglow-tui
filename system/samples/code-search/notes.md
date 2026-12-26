binary search, cs lesson

needs SORTED list!! each step halves -> O(log n), linear is O(n)

```python
def find(items, target):
    low, high = 0, len(items) - 1
    while low <= high:
        mid = (low + high) // 2
        if items[mid] == target
            return mid
        if items[mid] < target:
            low = mid + 1
        else:
            high = mid - 1
    return -1
```

1000 items -> max 10 steps, 1000000 -> 20

run with `python3 find.py --size 1000`
common mistake: high = len(items) -> index error
