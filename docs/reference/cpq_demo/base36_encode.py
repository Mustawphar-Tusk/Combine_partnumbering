"""Reference Dean base-36 encode helper supplied with the CPQ demo assets.
The production equivalent is cfg.fn_Base36Encode (sql/) and the SPA helper."""
def encode(n: int, width: int) -> str:
    """Turn an integer into a base-36 string, left-padded with '0' to `width`.
    encode(87265, 4) -> "1VC1"     encode(1, 4) -> "0001"
    Hint: loop while n > 0: take n % 36, look up DIGITS[...], then n //= 36.
    Collect the characters, reverse them, then use str.rjust(width, "0").
    """
    if n == 0:
        return "0".rjust(width, "0")
    
    chars = []
    while n > 0:
        chars.append(DIGITS[n % 36])
        n //= 36

    result = "".join(reversed(chars))
    if len(result) > width:
        raise ValueError(f"Encoded value '{result}' exceeds specified width {width}.")     
              
    return result.rjust(width, "0")
