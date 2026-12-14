from dataclasses import dataclass, field

from .exceptions import InsufficientFunds


@dataclass
class Account:
    """Bank account of a customer."""

    number: str
    holder: str
    balance: float = 0.0
    history: list = field(default_factory=list)

    def deposit(self, amount: float) -> float:
        """Add money to the account.

        Args:
            amount (float): sum to deposit, strictly positive.

        Returns:
            float: the new balance.
        """
        if amount <= 0:
            raise ValueError("The amount must be positive.")
        self.balance += amount
        self.history.append(("deposit", amount))
        return self.balance

    def withdraw(self, amount: float, reason: str = "") -> float:
        """Take money out of the account.

        Args:
            amount (float): sum to withdraw.

        Returns:
            float: the new balance.
        """
        if amount > self.balance:
            raise InsufficientFunds(self.number, amount, self.balance)
        self.balance -= amount
        self.history.append(("withdrawal", amount, reason))
        return self.balance

    def statement(self, count):
        return self.history[-count:]


def open_account(holder: str, initial_deposit: float = 0.0) -> Account:
    """Create a new account for a customer.

    Args:
        customer (str): name of the account holder.
        initial_deposit (float): first deposit.
    """
    account = Account(number=_generate_number(), holder=holder)
    if initial_deposit:
        account.deposit(initial_deposit)
    return account


def _generate_number() -> str:
    import uuid

    return "MA" + uuid.uuid4().hex[:10].upper()
