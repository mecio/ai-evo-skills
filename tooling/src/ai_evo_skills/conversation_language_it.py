"""Italian conversation text, retained for existing users."""


COMMAND_ERRORS = {
    "use /language en or /language it": "Usa /language en oppure /language it.",
    "invalid /run profile": "Profilo /run non valido.",
    "invalid /approve reference": "Riferimento /approve non valido.",
    "use /approve-plan <sha256>": "Usa /approve-plan <sha256> con il digest esatto del piano.",
    "invalid /revoke reference": "Riferimento /revoke non valido.",
    "use /skill recipe [name] or /skill cmd [name]": "Usa /skill recipe [nome] oppure /skill cmd [nome].",
    "unknown command; use /help": "Comando sconosciuto; usa /help.",
}


def render(text: str) -> str:
    if text in COMMAND_ERRORS:
        return COMMAND_ERRORS[text]
    if text == "Language: it. Use /language en|it to change it.":
        return "Lingua: it. Usa /language en|it per cambiarla."
    if text.startswith("Cambio di canale "):
        for status, label in (("transferred", "completato"), ("cancelled", "annullato"),
                              ("denied", "rifiutato")):
            text = text.replace(f"Cambio di canale {status} per issue-",
                                f"Cambio di canale {label} per issue-")
    if text.startswith("Language set to "):
        return text.replace("Language set to ", "Lingua impostata su ").replace(
            " for this conversation.", " per questa conversazione.")
    return text
