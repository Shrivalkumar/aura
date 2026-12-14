def fib(n):
    a, b = 0, 1
    res = []
    for _ in range(n):
        res.append(str(a))
        a, b = b, a + b
    return ' '.join(res)

output = fib(10)
print(output)
with open('fib_out.txt', 'w') as f:
    f.write(output)
