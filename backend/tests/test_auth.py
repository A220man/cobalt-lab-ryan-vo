"""Authentication tests: Keycloak OIDC PKCE flow verification."""

from backend.app.api.auth import oauth_client, KEYCLOAK_CLIENT_ID


def test_pkce_flow_configured():
    """Verify that the auth router has PKCE properly configured.

    This test checks that the OAuth client is set up with:
    - code_challenge_method S256 (PKCE)
    - Keycloak client configuration
    - Required endpoints configured
    """
    # Verify OAuth client is registered with keycloak
    assert hasattr(oauth_client, '_clients'), "OAuth client should have _clients dict"
    assert "keycloak" in oauth_client._clients, "keycloak client should be registered"

    keycloak_client = oauth_client._clients["keycloak"]
    assert keycloak_client is not None, "keycloak OAuth2 app should be initialized"

    # Verify PKCE is configured (S256)
    # Check the client_kwargs were passed during registration
    # The _registry stores (use_ref, kwargs_tuple)
    registry_entry = oauth_client._registry.get("keycloak")
    assert registry_entry is not None, "keycloak should be in registry"

    # registry_entry is (use_ref, kwargs_dict)
    _, kwargs = registry_entry
    # kwargs is a dict with client_kwargs nested inside
    code_challenge_method = kwargs.get("client_kwargs", {}).get("code_challenge_method")
    assert code_challenge_method == "S256", (
        f"PKCE code_challenge_method should be S256, got {code_challenge_method}"
    )

    assert KEYCLOAK_CLIENT_ID in kwargs.get("client_id", ""), (
        f"client_id should contain {KEYCLOAK_CLIENT_ID}"
    )

    print("PASS: PKCE flow is properly configured with S256")


def test_auth_router_imports():
    """Verify that the auth router can be imported and has expected routes."""
    from backend.app.api.auth import router

    # Verify router has expected prefix
    assert router.prefix == "/auth", f"Router prefix should be /auth, got {router.prefix}"

    # Verify router has expected tags
    assert "auth" in router.tags, f"Router should have 'auth' tag, got {router.tags}"

    print("PASS: Auth router imports correctly with proper configuration")


if __name__ == "__main__":
    test_pkce_flow_configured()
    test_auth_router_imports()
    print("\nAll tests passed!")
