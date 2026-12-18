# 14-Topic Algorithmic Problem-Solving & 7-Point Technical Explanation Guide

Structured for live technical interviews and AI evaluation reasoning reviews across all 14 core CS fundamentals implemented and differential-tested in [`src/debuglabs/dsa_oracle.py`](../src/debuglabs/dsa_oracle.py).

Every entry follows the 7-point verbal reasoning checklist:
1. **Problem** | 2. **Assumptions** | 3. **Approach** | 4. **Why** | 5. **Complexity** | 6. **Edge Cases** | 7. **Improvements**

---

| # | Topic | Function | Optimal Complexity | Core Invariant & Key Edge Cases |
| :---: | :--- | :--- | :---: | :--- |
| 01 | Arrays & Strings | `max_subarray_kadane` | `O(n)` time, `O(1)` space | Reset running sum only when `cur < 0`; initialize `best = nums[0]` (not `0`) so all-negative inputs return the least-negative element. |
| 02 | Hash Maps | `subarray_sum_equals_k` | `O(n)` time, `O(n)` space | Seed `seen[0] = 1` before loop; works with negative numbers and repeated zeros where sliding window fails. |
| 03 | Two Pointers | `container_with_most_water` | `O(n)` time, `O(1)` space | Advance the shorter wall because moving the taller wall can only decrease width without increasing the limiting height. |
| 04 | Sliding Window | `longest_substring_at_most_k_distinct` | `O(n)` time, `O(k)` space | Delete keys reaching count `0` so `len(counts)` tracks exact distinct cardinality; guard `k <= 0`. |
| 05 | Binary Search | `min_batch_rate` | `O(n log M)` time, `O(1)` space | Answer space `[1, max(piles)]` is monotonic; integer ceiling `(p + mid - 1) // mid` avoids float drift; reject `hours < len(piles)`. |
| 06 | Stack & Queue | `largest_rectangle_histogram` | `O(n)` time, `O(n)` space | Monotonic increasing stack records earliest left-extendable index `start` when popping taller bars; flush remaining stack at `n`. |
| 07 | Linked List | `detect_cycle_entry` | `O(n)` time, `O(1)` space | Floyd's meeting point satisfies `d(head, entry) == d(meet, entry) (mod C)`; guard empty & single-node self-loop. |
| 08 | Trees | `lowest_common_ancestor` | `O(n)` time, `O(h)` space | Post-order DFS bubbles `(ans, has_p, has_q)` so missing target nodes return `None` cleanly instead of false-positive partial matches. |
| 09 | Graphs | `dijkstra_shortest_paths` | `O((V+E) log V)` time | Reject negative weights explicitly; discard stale heap entries (`if d > dist[u]: continue`); return `-1` for unreachable nodes. |
| 10 | Dynamic Programming | `longest_increasing_subsequence_len` | `O(n log n)` time, `O(n)` space | Maintain minimal tail value per length via `bisect_left` (strict inequality prevents duplicates from extending length). |
| 11 | Greedy / Sweep-Line | `min_meeting_rooms` | `O(n log n)` time, `O(n)` space | Sort `(timestamp, delta)` with `-1` before `+1` at equal timestamps for half-open `[start, end)` semantics; ignore zero-length `[t, t)`. |
| 12 | Heap | `kth_largest` | `O(n log k)` time, `O(k)` space | Maintain bounded min-heap of size `k` using `heapreplace` for streaming inputs without sorting the full stream. |
| 13 | Recursion / D&C | `count_inversions` | `O(n log n)` time, `O(n)` space | When `arr[i] <= arr[j]` take left element (stability avoids miscounting equal elements); right element contributes `mid - i` inversions. |
| 14 | Backtracking | `n_queens_count` | Bitmask pruned search | Track occupied columns and left/right diagonals in 3 integer bitmasks; iterate lowest set bit via `avail & -avail`. |
