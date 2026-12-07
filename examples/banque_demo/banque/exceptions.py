class SoldeInsuffisant(Exception):
    """Levée quand le solde ne permet pas l'opération."""

    def __init__(self, numero, montant, solde):
        super().__init__(f"Compte {numero} : solde {solde} insuffisant pour {montant}.")


class VirementRefuse(Exception):
    pass
