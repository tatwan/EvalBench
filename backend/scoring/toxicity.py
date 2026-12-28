from backend.scoring.lazy_model import LazyModel


def _load():
    from detoxify import Detoxify
    return Detoxify("original")


_model = LazyModel(_load)


def is_available() -> bool:
    try:
        import detoxify
        return True
    except ImportError:
        return False

def compute_toxicity(output_text: str) -> float:
    if not output_text.strip():
        return 0.0
    model = _model.get()
    results = model.predict(output_text)
    return float(results.get("toxicity", 0.0))
