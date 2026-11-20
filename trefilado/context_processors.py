def csp(request):
    """Expone el nonce de CSP a las plantillas (<script nonce="{{ csp_nonce }}">)."""
    return {"csp_nonce": getattr(request, "csp_nonce", "")}
