"""14 canonical interview algorithms paired with independent brute-force oracles.

Covers all 14 core CS/DSA topics with zero external dependencies for differential
property-based verification (optimal implementation vs. exhaustive oracle).
"""

from __future__ import annotations

import bisect
import heapq
import itertools
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional


# 1. Arrays & Strings — Maximum Subarray Sum (Kadane's O(n))
def max_subarray_kadane(nums: list[int]) -> int:
    if not nums:
        raise ValueError("nums must be non-empty")
    best = cur = nums[0]
    for x in nums[1:]:
        cur = x if cur < 0 else cur + x
        if cur > best:
            best = cur
    return best


def max_subarray_oracle(nums: list[int]) -> int:
    if not nums:
        raise ValueError("nums must be non-empty")
    return max(sum(nums[i : j + 1]) for i in range(len(nums)) for j in range(i, len(nums)))


# 2. Hash Maps — Count Subarrays Summing to K (Prefix-Sum HashMap O(n))
def subarray_sum_equals_k(nums: list[int], k: int) -> int:
    seen: dict[int, int] = defaultdict(int)
    seen[0] = 1
    prefix = 0
    total = 0
    for x in nums:
        prefix += x
        total += seen[prefix - k]
        seen[prefix] += 1
    return total


def subarray_sum_equals_k_oracle(nums: list[int], k: int) -> int:
    count = 0
    for i in range(len(nums)):
        s = 0
        for j in range(i, len(nums)):
            s += nums[j]
            if s == k:
                count += 1
    return count


# 3. Two Pointers — Container With Most Water (O(n))
def container_with_most_water(heights: list[int]) -> int:
    left, right = 0, len(heights) - 1
    best = 0
    while left < right:
        h = heights[left] if heights[left] < heights[right] else heights[right]
        area = h * (right - left)
        if area > best:
            best = area
        if heights[left] < heights[right]:
            left += 1
        else:
            right -= 1
    return best


def container_with_most_water_oracle(heights: list[int]) -> int:
    best = 0
    for i in range(len(heights)):
        for j in range(i + 1, len(heights)):
            area = min(heights[i], heights[j]) * (j - i)
            if area > best:
                best = area
    return best


# 4. Sliding Window — Longest Substring with At Most K Distinct Characters (O(n))
def longest_substring_at_most_k_distinct(s: str, k: int) -> int:
    if k <= 0 or not s:
        return 0
    counts: dict[str, int] = {}
    left = 0
    best = 0
    for right, ch in enumerate(s):
        counts[ch] = counts.get(ch, 0) + 1
        while len(counts) > k:
            lch = s[left]
            counts[lch] -= 1
            if counts[lch] == 0:
                del counts[lch]
            left += 1
        if right - left + 1 > best:
            best = right - left + 1
    return best


def longest_substring_at_most_k_distinct_oracle(s: str, k: int) -> int:
    if k <= 0 or not s:
        return 0
    best = 0
    for i in range(len(s)):
        seen: set[str] = set()
        for j in range(i, len(s)):
            seen.add(s[j])
            if len(seen) > k:
                break
            best = max(best, j - i + 1)
    return best


# 5. Binary Search — Minimum Rate to Finish Batches Within H Hours (O(n log max(piles)))
def min_batch_rate(piles: list[int], hours: int) -> int:
    if not piles or hours < len(piles):
        raise ValueError("Impossible schedule")
    lo, hi = 1, max(piles)
    while lo < hi:
        mid = (lo + hi) // 2
        needed = sum((p + mid - 1) // mid for p in piles)
        if needed <= hours:
            hi = mid
        else:
            lo = mid + 1
    return lo


def min_batch_rate_oracle(piles: list[int], hours: int) -> int:
    if not piles or hours < len(piles):
        raise ValueError("Impossible schedule")
    for rate in range(1, max(piles) + 1):
        if sum((p + rate - 1) // rate for p in piles) <= hours:
            return rate
    raise AssertionError("Unreachable")


# 6. Stack & Queue — Largest Rectangle in Histogram (Monotonic Stack O(n))
def largest_rectangle_histogram(heights: list[int]) -> int:
    stack: list[tuple[int, int]] = []  # (start_idx, height)
    best = 0
    for i, h in enumerate(heights):
        start = i
        while stack and stack[-1][1] > h:
            idx, prev_h = stack.pop()
            area = prev_h * (i - idx)
            if area > best:
                best = area
            start = idx
        stack.append((start, h))
    n = len(heights)
    for idx, h in stack:
        area = h * (n - idx)
        if area > best:
            best = area
    return best


def largest_rectangle_histogram_oracle(heights: list[int]) -> int:
    best = 0
    for i in range(len(heights)):
        min_h = heights[i]
        for j in range(i, len(heights)):
            if heights[j] < min_h:
                min_h = heights[j]
            area = min_h * (j - i + 1)
            if area > best:
                best = area
    return best


# 7. Linked List — Cycle Entry Node Detection (Floyd's O(n) time, O(1) extra space)
class ListNode:
    __slots__ = ("val", "next")

    def __init__(self, val: int, nxt: Optional["ListNode"] = None) -> None:
        self.val = val
        self.next = nxt


def detect_cycle_entry(head: Optional[ListNode]) -> Optional[ListNode]:
    slow = fast = head
    while fast is not None and fast.next is not None:
        assert slow is not None
        slow = slow.next
        fast = fast.next.next
        if slow is fast:
            ptr = head
            while ptr is not slow:
                assert ptr is not None and slow is not None
                ptr = ptr.next
                slow = slow.next
            return ptr
    return None


def detect_cycle_entry_oracle(head: Optional[ListNode]) -> Optional[ListNode]:
    visited: set[int] = set()
    cur = head
    while cur is not None:
        oid = id(cur)
        if oid in visited:
            return cur
        visited.add(oid)
        cur = cur.next
    return None


# 8. Trees — Lowest Common Ancestor in Binary Tree (Post-Order O(n))
@dataclass
class TreeNode:
    val: int
    left: Optional["TreeNode"] = None
    right: Optional["TreeNode"] = None


def lowest_common_ancestor(root: Optional[TreeNode], p: int, q: int) -> Optional[int]:
    def dfs(node: Optional[TreeNode]) -> tuple[Optional[int], bool, bool]:
        if node is None:
            return (None, False, False)
        l_ans, l_p, l_q = dfs(node.left)
        if l_ans is not None:
            return (l_ans, True, True)
        r_ans, r_p, r_q = dfs(node.right)
        if r_ans is not None:
            return (r_ans, True, True)
        has_p = l_p or r_p or node.val == p
        has_q = l_q or r_q or node.val == q
        return (node.val if (has_p and has_q) else None, has_p, has_q)

    return dfs(root)[0]


def lowest_common_ancestor_oracle(root: Optional[TreeNode], p: int, q: int) -> Optional[int]:
    def find_path(node: Optional[TreeNode], target: int, path: list[int]) -> bool:
        if node is None:
            return False
        path.append(node.val)
        if node.val == target:
            return True
        if find_path(node.left, target, path) or find_path(node.right, target, path):
            return True
        path.pop()
        return False

    path_p: list[int] = []
    path_q: list[int] = []
    if not find_path(root, p, path_p) or not find_path(root, q, path_q):
        return None
    lca: Optional[int] = None
    for a, b in zip(path_p, path_q):
        if a == b:
            lca = a
        else:
            break
    return lca


# 9. Graphs — Non-Negative Weighted Shortest Paths (Dijkstra O((V+E) log V) vs Bellman-Ford)
def dijkstra_shortest_paths(n: int, edges: list[tuple[int, int, int]], src: int) -> list[int]:
    adj: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for u, v, w in edges:
        if w < 0:
            raise ValueError("Dijkstra requires non-negative weights")
        adj[u].append((v, w))
    INF = 10**18
    dist = [INF] * n
    dist[src] = 0
    pq: list[tuple[int, int]] = [(0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return [-1 if d == INF else d for d in dist]


def bellman_ford_oracle(n: int, edges: list[tuple[int, int, int]], src: int) -> list[int]:
    INF = 10**18
    dist = [INF] * n
    dist[src] = 0
    for _ in range(n - 1):
        changed = False
        for u, v, w in edges:
            if dist[u] != INF and dist[u] + w < dist[v]:
                dist[v] = dist[u] + w
                changed = True
        if not changed:
            break
    return [-1 if d == INF else d for d in dist]


# 10. Dynamic Programming — Longest Strictly Increasing Subsequence Length (Patience O(n log n))
def longest_increasing_subsequence_len(nums: list[int]) -> int:
    tails: list[int] = []
    for x in nums:
        idx = bisect.bisect_left(tails, x)
        if idx == len(tails):
            tails.append(x)
        else:
            tails[idx] = x
    return len(tails)


def longest_increasing_subsequence_oracle(nums: list[int]) -> int:
    if not nums:
        return 0
    dp = [1] * len(nums)
    for i in range(len(nums)):
        for j in range(i):
            if nums[j] < nums[i] and dp[j] + 1 > dp[i]:
                dp[i] = dp[j] + 1
    return max(dp)


# 11. Greedy Algorithms — Minimum Concurrent Rooms for Half-Open Intervals [start, end) (O(n log n))
def min_meeting_rooms(intervals: list[tuple[int, int]]) -> int:
    events: list[tuple[int, int]] = []
    for start, end in intervals:
        if end < start:
            raise ValueError("Invalid interval")
        if start == end:
            continue
        # Process departures (-1) before arrivals (+1) at identical timestamp
        events.append((start, 1))
        events.append((end, -1))
    events.sort()
    cur = best = 0
    for _, delta in events:
        cur += delta
        if cur > best:
            best = cur
    return best


def min_meeting_rooms_oracle(intervals: list[tuple[int, int]]) -> int:
    valid = [(s, e) for s, e in intervals if s < e]
    if not valid:
        return 0
    points = sorted({s for s, _ in valid})
    return max(sum(1 for s, e in valid if s <= t < e) for t in points)


# 12. Heap — K-th Largest Element (Size-K Min-Heap O(n log k))
def kth_largest(nums: list[int], k: int) -> int:
    if k < 1 or k > len(nums):
        raise ValueError("k out of range")
    heap: list[int] = []
    for x in nums:
        if len(heap) < k:
            heapq.heappush(heap, x)
        elif x > heap[0]:
            heapq.heapreplace(heap, x)
    return heap[0]


def kth_largest_oracle(nums: list[int], k: int) -> int:
    if k < 1 or k > len(nums):
        raise ValueError("k out of range")
    return sorted(nums, reverse=True)[k - 1]


# 13. Recursion / Divide & Conquer — Inversion Count (Merge Sort O(n log n))
def count_inversions(nums: list[int]) -> int:
    arr = list(nums)

    def sort_count(lo: int, hi: int) -> int:
        if hi - lo <= 1:
            return 0
        mid = (lo + hi) // 2
        inv = sort_count(lo, mid) + sort_count(mid, hi)
        merged: list[int] = []
        i, j = lo, mid
        while i < mid and j < hi:
            if arr[i] <= arr[j]:
                merged.append(arr[i])
                i += 1
            else:
                merged.append(arr[j])
                inv += mid - i
                j += 1
        merged.extend(arr[i:mid])
        merged.extend(arr[j:hi])
        arr[lo:hi] = merged
        return inv

    return sort_count(0, len(arr))


def count_inversions_oracle(nums: list[int]) -> int:
    return sum(1 for i in range(len(nums)) for j in range(i + 1, len(nums)) if nums[i] > nums[j])


# 14. Backtracking — N-Queens Solution Count (Bitmask Pruning vs Permutation Oracle)
def n_queens_count(n: int) -> int:
    if n <= 0:
        return 0
    full = (1 << n) - 1
    total = 0

    def dfs(cols: int, d1: int, d2: int) -> None:
        nonlocal total
        if cols == full:
            total += 1
            return
        avail = full & ~(cols | d1 | d2)
        while avail:
            bit = avail & -avail
            avail -= bit
            dfs(cols | bit, (d1 | bit) << 1, (d2 | bit) >> 1)

    dfs(0, 0, 0)
    return total


def n_queens_oracle(n: int) -> int:
    if n <= 0:
        return 0
    count = 0
    for perm in itertools.permutations(range(n)):
        if len({r - c for r, c in enumerate(perm)}) == n and len({r + c for r, c in enumerate(perm)}) == n:
            count += 1
    return count
