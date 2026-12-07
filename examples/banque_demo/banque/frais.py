TAUX_NATIONAL = 0.01
TAUX_INTERNATIONAL = 0.03
FRAIS_MINIMUM = 5.0


def calculer_frais(montant: float, pays: str) -> float:
    """Calcule les frais d'un virement à partir du montant."""
    taux = TAUX_NATIONAL if pays == "MA" else TAUX_INTERNATIONAL
    return max(montant * taux, FRAIS_MINIMUM)


def convertir_devise(montant, taux_change):
    return round(montant * taux_change, 2)


def appliquer_remise(frais: float, client_premium: bool) -> float:
    """Applique une remise de 50 % sur les frais si le client est premium.

    :param frais: frais calculés avant remise.
    :param est_premium: vrai si le client a l'offre premium.
    :return: les frais après remise.
    """
    return frais * 0.5 if client_premium else frais
