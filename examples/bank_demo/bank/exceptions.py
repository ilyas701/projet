class InsufficientFunds(Exception):
    """Raised when the balance does not allow the operation."""

    def __init__(self, number, amount, balance):
        super().__init__(f"Account {number}: balance {balance} is too low for {amount}.")


class TransferRejected(Exception):
    pass
