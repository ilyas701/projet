DOMESTIC_RATE = 0.01
INTERNATIONAL_RATE = 0.03
MINIMUM_FEE = 5.0


def compute_fee(amount: float, country: str) -> float:
    """Compute the fee of a transfer from its amount."""
    rate = DOMESTIC_RATE if country == "MA" else INTERNATIONAL_RATE
    return max(amount * rate, MINIMUM_FEE)


def convert_currency(amount, exchange_rate):
    return round(amount * exchange_rate, 2)


def apply_discount(fee: float, premium_customer: bool) -> float:
    """Apply a 50 % discount on the fee if the customer is premium.

    :param fee: fee computed before the discount.
    :param is_premium_customer: true if the customer has the premium plan.
    :return: the fee after the discount.
    """
    return fee * 0.5 if premium_customer else fee
