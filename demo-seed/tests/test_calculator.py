from calculator import add, divide, multiply, subtract


def test_add():
    assert add(2, 3) == 5


def test_subtract():
    assert subtract(5, 3) == 2


def test_multiply():
    assert multiply(2, 4) == 8


def test_divide_by_zero():
    # Deliberately failing: dividing by zero raises, it does not return 0.
    assert divide(10, 0) == 0
