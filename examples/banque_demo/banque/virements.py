from .comptes import Compte
from .exceptions import VirementRefuse
from .frais import calculer_frais

PLAFOND_JOURNALIER = 50_000


def effectuer_virement(source: Compte, destination: Compte, montant: float, pays: str = "MA") -> dict:
    """Transfère de l'argent entre deux comptes en appliquant les frais.

    Args:
        source (Compte): compte débité.
        destination (Compte): compte crédité.
        montant (float): somme envoyée.
        pays (str): code du pays de destination.

    Returns:
        dict: le reçu du virement.
    """
    if montant > PLAFOND_JOURNALIER:
        raise VirementRefuse("Plafond journalier dépassé.")
    frais = calculer_frais(montant, pays)
    source.retirer(montant + frais, motif=f"virement vers {destination.numero}")
    destination.deposer(montant)
    return {"montant": montant, "frais": frais, "de": source.numero, "vers": destination.numero}


def verifier_plafond(montant_jour, nouveau_montant):
    return montant_jour + nouveau_montant <= PLAFOND_JOURNALIER


class OrdrePermanent:
    def __init__(self, source: Compte, destination: Compte, montant: float, jour_du_mois: int):
        self.source = source
        self.destination = destination
        self.montant = montant
        self.jour_du_mois = jour_du_mois

    def executer(self, jour):
        """Exécute l'ordre si on est au bon jour du mois, en utilisant date."""
        if jour == self.jour_du_mois:
            return effectuer_virement(self.source, self.destination, self.montant)
        return None
