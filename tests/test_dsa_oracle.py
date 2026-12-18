"""Differential fuzz tests proving all 14 optimal DSA algorithms match their brute-force oracles."""

from __future__ import annotations

import random

import pytest

from debuglabs import dsa_oracle as dsa


def test_01_arrays_kadane_differential():
    rng = random.Random(101)
    assert dsa.max_subarray_kadane([-5, -2, -9]) == -2
    with pytest.raises(ValueError):
        dsa.max_subarray_kadane([])
    for _ in range(60):
        arr = [rng.randint(-20, 20) for _ in range(rng.randint(1, 25))]
        assert dsa.max_subarray_kadane(arr) == dsa.max_subarray_oracle(arr)


def test_02_hash_maps_subarray_sum_k_differential():
    rng = random.Random(102)
    assert dsa.subarray_sum_equals_k([0, 0, 0], 0) == 6
    for _ in range(60):
        arr = [rng.randint(-5, 5) for _ in range(rng.randint(0, 22))]
        k = rng.randint(-10, 10)
        assert dsa.subarray_sum_equals_k(arr, k) == dsa.subarray_sum_equals_k_oracle(arr, k)


def test_03_two_pointers_water_differential():
    rng = random.Random(103)
    assert dsa.container_with_most_water([5]) == 0
    for _ in range(60):
        heights = [rng.randint(0, 30) for _ in range(rng.randint(0, 25))]
        assert dsa.container_with_most_water(heights) == dsa.container_with_most_water_oracle(heights)


def test_04_sliding_window_k_distinct_differential():
    rng = random.Random(104)
    assert dsa.longest_substring_at_most_k_distinct("abc", 0) == 0
    alphabet = "abcdef"
    for _ in range(60):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 25)))
        k = rng.randint(0, 6)
        assert dsa.longest_substring_at_most_k_distinct(s, k) == dsa.longest_substring_at_most_k_distinct_oracle(s, k)


def test_05_binary_search_min_batch_rate_differential():
    rng = random.Random(105)
    with pytest.raises(ValueError):
        dsa.min_batch_rate([10, 20], 1)
    for _ in range(50):
        piles = [rng.randint(1, 40) for _ in range(rng.randint(1, 12))]
        hours = rng.randint(len(piles), len(piles) * 5)
        assert dsa.min_batch_rate(piles, hours) == dsa.min_batch_rate_oracle(piles, hours)


def test_06_monotonic_stack_histogram_differential():
    rng = random.Random(106)
    assert dsa.largest_rectangle_histogram([]) == 0
    for _ in range(60):
        heights = [rng.randint(0, 25) for _ in range(rng.randint(0, 25))]
        assert dsa.largest_rectangle_histogram(heights) == dsa.largest_rectangle_histogram_oracle(heights)


def test_07_linked_list_floyd_cycle_differential():
    rng = random.Random(107)
    assert dsa.detect_cycle_entry(None) is None
    for _ in range(40):
        n = rng.randint(1, 20)
        nodes = [dsa.ListNode(i) for i in range(n)]
        for i in range(n - 1):
            nodes[i].next = nodes[i + 1]
        if rng.random() < 0.65:
            entry_idx = rng.randint(0, n - 1)
            nodes[-1].next = nodes[entry_idx]
        assert dsa.detect_cycle_entry(nodes[0]) is dsa.detect_cycle_entry_oracle(nodes[0])


def test_08_trees_lca_differential():
    rng = random.Random(108)
    for _ in range(40):
        n = rng.randint(1, 18)
        vals = list(range(1, n + 1))
        rng.shuffle(vals)
        nodes = [dsa.TreeNode(v) for v in vals]
        for i in range(1, n):
            parent = nodes[(i - 1) // 2]
            if i % 2 == 1:
                parent.left = nodes[i]
            else:
                parent.right = nodes[i]
        p = rng.choice(vals + [999])
        q = rng.choice(vals + [999])
        assert dsa.lowest_common_ancestor(nodes[0], p, q) == dsa.lowest_common_ancestor_oracle(nodes[0], p, q)


def test_09_graphs_dijkstra_vs_bellman_ford():
    rng = random.Random(109)
    with pytest.raises(ValueError):
        dsa.dijkstra_shortest_paths(2, [(0, 1, -1)], 0)
    for _ in range(40):
        n = rng.randint(2, 12)
        edges = [
            (rng.randrange(n), rng.randrange(n), rng.randint(0, 20))
            for _ in range(rng.randint(1, n * 3))
        ]
        src = rng.randrange(n)
        assert dsa.dijkstra_shortest_paths(n, edges, src) == dsa.bellman_ford_oracle(n, edges, src)


def test_10_dp_lis_differential():
    rng = random.Random(110)
    assert dsa.longest_increasing_subsequence_len([]) == 0
    for _ in range(60):
        nums = [rng.randint(-15, 15) for _ in range(rng.randint(0, 25))]
        assert dsa.longest_increasing_subsequence_len(nums) == dsa.longest_increasing_subsequence_oracle(nums)


def test_11_greedy_meeting_rooms_differential():
    rng = random.Random(111)
    assert dsa.min_meeting_rooms([(1, 5), (5, 10)]) == 1  # half-open touching boundary
    assert dsa.min_meeting_rooms([(3, 3)]) == 0
    for _ in range(60):
        intervals = []
        for _ in range(rng.randint(0, 20)):
            s = rng.randint(0, 25)
            e = s + rng.randint(0, 10)
            intervals.append((s, e))
        assert dsa.min_meeting_rooms(intervals) == dsa.min_meeting_rooms_oracle(intervals)


def test_12_heap_kth_largest_differential():
    rng = random.Random(112)
    with pytest.raises(ValueError):
        dsa.kth_largest([1, 2], 3)
    for _ in range(60):
        nums = [rng.randint(-50, 50) for _ in range(rng.randint(1, 30))]
        k = rng.randint(1, len(nums))
        assert dsa.kth_largest(nums, k) == dsa.kth_largest_oracle(nums, k)


def test_13_recursion_inversions_differential():
    rng = random.Random(113)
    assert dsa.count_inversions([1, 1, 1]) == 0
    for _ in range(60):
        nums = [rng.randint(-10, 10) for _ in range(rng.randint(0, 25))]
        assert dsa.count_inversions(nums) == dsa.count_inversions_oracle(nums)


def test_14_backtracking_n_queens_differential():
    for n in range(1, 8):
        assert dsa.n_queens_count(n) == dsa.n_queens_oracle(n)
    assert dsa.n_queens_count(8) == 92
