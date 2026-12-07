from dataclasses import dataclass, field

from .exceptions import SoldeInsuffisant


@dataclass
class Compte:
    """Compte bancaire d'un client."""

    numero: str
    titulaire: str
    solde: float = 0.0
    historique: list = field(default_factory=list)

    def deposer(self, montant: float) -> float:
        """Ajoute de l'argent sur le compte.

        Args:
            montant (float): somme à déposer, strictement positive.

        Returns:
            float: le nouveau solde.
        """
        if montant <= 0:
            raise ValueError("Le montant doit être positif.")
        self.solde += montant
        self.historique.append(("depot", montant))
        return self.solde

    def retirer(self, montant: float, motif: str = "") -> float:
        """Retire de l'argent du compte.

        Args:
            montant (float): somme à retirer.

        Returns:
            float: le nouveau solde.
        """
        if montant > self.solde:
            raise SoldeInsuffisant(self.numero, montant, self.solde)
        self.solde -= montant
        self.historique.append(("retrait", montant, motif))
        return self.solde

    def releve(self, nb_operations):
        return self.historique[-nb_operations:]


def ouvrir_compte(titulaire: str, depot_initial: float = 0.0) -> Compte:
    """Crée un nouveau compte pour un client.

    Args:
        client (str): nom du titulaire.
        depot_initial (float): premier dépôt.
    """
    compte = Compte(numero=_generer_numero(), titulaire=titulaire)
    if depot_initial:
        compte.deposer(depot_initial)
    return compte


def _generer_numero() -> str:
    import uuid

    return "MA" + uuid.uuid4().hex[:10].upper()
