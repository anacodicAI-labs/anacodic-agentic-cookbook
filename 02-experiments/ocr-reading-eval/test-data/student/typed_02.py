Q4. Write a function that returns the largest number in a list.
def largest(nums):
    best = 0
    for n in nums:
        if n > best:
            best = n
    return best
