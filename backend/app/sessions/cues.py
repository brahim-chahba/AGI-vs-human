"""Next spoken cue for the presenter (French). Shown only in the presenter drawer."""

from __future__ import annotations

from .rules import State

INTRO = {
    "q1": "« Découvrez la règle à partir des exemples. » Deux exemples, une grille test. 30 secondes.",
    "q2": "« Vous connaissez maintenant deux opérations. Appliquez A, puis B, sur la nouvelle grille. »",
    "q3a": "« Plusieurs règles sont-elles encore possibles ? Choisissez une réponse et indiquez votre confiance. »",
    "q3b": "« Un nouvel exemple apparaît. Gardez-vous votre première hypothèse ? »",
    "q3c": "« La même règle fonctionne-t-elle avec d’autres couleurs et d’autres positions ? »",
    "q4": "Nouveau problème. Le même modèle de raisonnement joue avec et sans vérificateur.",
}
RESULTS = {
    "q1": "Montrez la grille correcte, puis la rotation pas à pas. Deux exemples suffisent-ils à fixer la règle ?",
    "q2": "Montrez l'étape intermédiaire. Connaître A et B ne garantit pas de savoir les combiner.",
    "q3c": "Comparez les trois étapes : première hypothèse, révision après l'indice, test inédit.",
    "q4": "« Sur quelles grilles le vérificateur a-t-il aidé le modèle ? Sur lesquelles l’a-t-il induit en erreur ? »",
}


def cue(state: str, key: str | None, podium_step: int = 0) -> str:
    s = State(state)
    if s == State.LOBBY:
        return "Laissez la classe scanner le QR code. Lancez quand les noms sont affichés."
    if s == State.QUESTION_INTRO and key:
        return INTRO.get(key, "") + " — Espace pour lancer le chrono."
    if s == State.QUESTION_OPEN:
        return "Chrono en cours. L pour verrouiller plus tôt."
    if s == State.QUESTION_CLOSED:
        if key in ("q3a", "q3b"):
            return "Réponses verrouillées. Ne révélez rien : Espace pour la suite de la manche."
        return "Temps écoulé. Les résultats arrivent."
    if s == State.RESULTS and key:
        return RESULTS.get(key, "Commentez le résultat.") + " — Espace : classement."
    if s == State.LEADERBOARD:
        return "Classement. Espace : question suivante."
    if s == State.PODIUM:
        if podium_step >= 4:
            return "« Ces résultats concernent les problèmes que nous avons testés. Que faudrait-il encore vérifier pour généraliser cette conclusion ? »"
        return "Podium : Espace pour révéler la place suivante."
    return "Session terminée. Exportez les résultats depuis la console."
