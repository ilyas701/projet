from .accounts import Account
from .exceptions import TransferRejected
from .fees import compute_fee

DAILY_LIMIT = 50_000


def make_transfer(source: Account, destination: Account, amount: float, country: str = "MA") -> dict:
    """Move money between two accounts and charge the fee.

    Args:
        source (Account): account that is debited.
        destination (Account): account that is credited.
        amount (float): sum sent.
        country (str): code of the destination country.

    Returns:
        dict: the transfer receipt.
    """
    if amount > DAILY_LIMIT:
        raise TransferRejected("Daily limit exceeded.")
    fee = compute_fee(amount, country)
    source.withdraw(amount + fee, reason=f"transfer to {destination.number}")
    destination.deposit(amount)
    return {"amount": amount, "fee": fee, "from": source.number, "to": destination.number}


def check_limit(daily_total, new_amount):
    return daily_total + new_amount <= DAILY_LIMIT


class StandingOrder:
    def __init__(self, source: Account, destination: Account, amount: float, day_of_month: int):
        self.source = source
        self.destination = destination
        self.amount = amount
        self.day_of_month = day_of_month

    def execute(self, day):
        """Run the order if today is the right day of the month, using date."""
        if day == self.day_of_month:
            return make_transfer(self.source, self.destination, self.amount)
        return None
