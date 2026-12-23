"""Erros do pipeline. O tipo diz se vale a pena tentar de novo."""


class ErroTransitorio(Exception):
    """Pode se resolver sozinho: a task deve ser repetida."""


class ErroDefinitivo(Exception):
    """Repetir não adianta. As DAGs o convertem em AirflowFailException."""
