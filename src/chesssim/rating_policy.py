"""Explicit competition rating choice, compatible with existing manifests."""


def rating_config(raw: dict, execution: str, error: type[ValueError]) -> dict:
    if "rated" not in raw:
        return {}
    rated = raw["rated"]
    if type(rated) is not bool:
        raise error("A opção de rating deve ser booleana")
    if rated and execution != "engine_full":
        raise error("Projeções estatísticas não podem valer rating")
    return {"rated": rated}
