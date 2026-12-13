from dotenv import load_dotenv
import json
import os
from providers import create_provider, get_factory

OBJECT_STORE_PROVIDERS = ("spaces", "r2")


def object_store_settings(provider=None, env=None):
    """The object-store attributes TranslationConfig carries, for `provider`
    (default: OBJECT_STORE, else "spaces"), read from `env` (default os.environ).

    Both providers fill the same spaces_* names, so spaces.py and its callers
    are provider-blind. SPACES_ENABLED stays the master switch for either.

      spaces: BUCKET_ENDPOINT / BUCKET_ACCESS_ID / BUCKET_SECRET, SPACES_BUCKET,
              SPACES_REGION, SPACES_PREFIX, SPACES_CDN_BASE
      r2:     R2_ACCOUNT_ID (or R2_ENDPOINT), R2_ACCESS_KEY_ID,
              R2_SECRET_ACCESS_KEY, R2_BUCKET, R2_PREFIX, R2_PUBLIC_BASE,
              R2_ZONE_ID (for cache purges of overwritten objects)
    """
    env = os.environ if env is None else env
    get = lambda k, d="": (env.get(k) or d).strip()
    provider = (provider or get("OBJECT_STORE", "spaces")).lower()
    enabled = get("SPACES_ENABLED", "0").lower() in ("1", "true", "yes")
    if provider not in OBJECT_STORE_PROVIDERS:
        # Not a crash: every process (and the watchdog's restarts) would die on
        # a typo. Off = local serving, the documented safe mode.
        import logging
        logging.getLogger("config").error(
            f"OBJECT_STORE={provider!r} is not one of {OBJECT_STORE_PROVIDERS}; "
            "object storage disabled, serving media locally")
        provider, enabled = "spaces", False
    common = {"object_store": provider, "spaces_enabled": enabled}
    if provider == "r2":
        account = get("R2_ACCOUNT_ID")
        endpoint = get("R2_ENDPOINT") or (
            f"https://{account}.r2.cloudflarestorage.com" if account else "")
        return {**common,
                "spaces_endpoint": endpoint,
                "spaces_access_key": get("R2_ACCESS_KEY_ID"),
                "spaces_secret_key": get("R2_SECRET_ACCESS_KEY"),
                "spaces_bucket": get("R2_BUCKET", "t9-media"),
                "spaces_region": "auto",
                "spaces_prefix": get("R2_PREFIX", "t9"),
                "spaces_cdn_base": get("R2_PUBLIC_BASE"),
                "r2_zone_id": get("R2_ZONE_ID")}
    return {**common,
            "spaces_endpoint": get("BUCKET_ENDPOINT"),     # e.g. https://spiraspira.nyc3.digitaloceanspaces.com
            "spaces_access_key": get("BUCKET_ACCESS_ID"),
            "spaces_secret_key": get("BUCKET_SECRET"),
            "spaces_bucket": get("SPACES_BUCKET", "spiraspira"),
            "spaces_region": get("SPACES_REGION", "nyc3"),
            "spaces_prefix": get("SPACES_PREFIX", "t9"),
            "spaces_cdn_base": get("SPACES_CDN_BASE",
                                   "https://spiraspira.nyc3.cdn.digitaloceanspaces.com"),
            "r2_zone_id": ""}


class TranslationConfig:
    """Configuration class for translation settings"""
    
    def __init__(self):
        home = os.environ.get("T9_HOME")
        if home:
            load_dotenv(os.path.join(home, ".env"))
        else:
            load_dotenv()
        # Load JSON-backed settings store and mirror its values into os.environ
        # so the existing os.getenv() reads below pick up persisted user settings.
        # Must run after load_dotenv (so first-run migration can seed from .env)
        # and before any os.getenv() call for a managed key.
        import settings_store
        settings_store.load()

        # API credentials
        self.deepseek_key = os.getenv("DEEPSEEK_KEY")
        self.openai_key = os.getenv("OPENAI_KEY")
        
        # Model settings - now stored with provider prefix
        self.translation_model = os.getenv("TRANSLATION_MODEL", "oai:o3-mini")
        self.advice_model = os.getenv("ADVICE_MODEL", "oai:o3-mini")
        
        # Debug mode
        self.debug_mode = os.getenv("DEBUG") == "True"
        
        # Paths
        self.script_dir = (home or os.path.dirname(os.path.abspath(__file__))) + "/"
        
        # WordPress / Fictioneer publishing
        self.wp_url = os.getenv("WP_URL", "")
        self.wp_username = os.getenv("WP_USERNAME", "")
        self.wp_app_password = os.getenv("WP_APP_PASSWORD", "")

        # Site branding
        self.site_name = os.getenv("SITE_NAME", "T9")
        self.public_site_name = os.getenv("PUBLIC_SITE_NAME", "Boonnovels")

        # Database backend: "sqlite" (default) or "mysql"
        self.db_backend = os.getenv("DB_BACKEND", "sqlite")
        self.mysql_host = os.getenv("MYSQL_HOST", "localhost")
        self.mysql_user = os.getenv("MYSQL_USER", "")
        self.mysql_pass = os.getenv("MYSQL_PASS", "")
        self.mysql_db = os.getenv("MYSQL_DB", "t9")
        self.mysql_port = int((os.getenv("MYSQL_PORT") or "").strip() or "3306")

        # Cloudflare (Turnstile + user-firewall API for comment IP bans)
        self.cf_turnstile_site_key = os.getenv("CF_TURNSTILE_SITE_KEY", "")
        self.cf_turnstile_secret_key = os.getenv("CF_TURNSTILE_SECRET_KEY", "")
        self.cf_api_email = os.getenv("CF_API_EMAIL", "")
        self.cf_api_key = os.getenv("CF_API_KEY", "")

        # Comment auto-moderation
        self.comment_automod_enabled = os.getenv("COMMENT_AUTOMOD_ENABLED", "0").lower() in ("1", "true", "yes")
        self.comment_automod_model = os.getenv("COMMENT_AUTOMOD_MODEL", "claude:claude-haiku-4-5")

        # Pronoun repair model — used by pronoun_repair.py to fix wrong-gender pronouns
        self.pronoun_repair_model = os.getenv("PRONOUN_REPAIR_MODEL", "claude:claude-haiku-4-5")

        # Grammar/spell check (local LanguageTool server) + LLM polish pass
        self.grammar_check_enabled = os.getenv("GRAMMAR_CHECK_ENABLED", "0").lower() in ("1", "true", "yes")
        self.languagetool_url = os.getenv("LANGUAGETOOL_URL", "http://127.0.0.1:8081")
        self.grammar_language = os.getenv("GRAMMAR_LANGUAGE", "en-US")
        self.polish_model = os.getenv("POLISH_MODEL", "claude:claude-sonnet-4-6")

        # May the translation model revise notes and correct gender on existing
        # entities (note_updates channel)? Changes are versioned either way
        # (entity_note_revisions / entity_gender_revisions).
        self.entity_note_updates = os.getenv("ENTITY_NOTE_UPDATES", "1").lower() in ("1", "true", "yes")
        self.footnote_inline_scan = os.getenv("FOOTNOTE_INLINE_SCAN", "1").lower() in ("1", "true", "yes")

        # Abort a streamed translation that looks like a token-repetition loop.
        # Off by default: it was built for a DeepSeek generation that looped,
        # and it false-fires on faithful reproductions of a source's own
        # horizontal rules. See TranslationEngine.repetition_guard.
        self.repetition_guard = os.getenv("REPETITION_GUARD", "0").lower() in ("1", "true", "yes")

        # Repair a complete-but-malformed chunk response instead of parking it
        # on the JSON Fix modal; a repair is used only when it is lossless.
        # See TranslationEngine._recover_unparseable_chunk / json_recovery.py.
        self.json_auto_repair = os.getenv("JSON_AUTO_REPAIR", "1").lower() in ("1", "true", "yes")

        # CLI providers: read-only MCP lookup tools (legacy names retained).
        # Books follow this default on Auto; On/Off per book win.
        self.claude_code_mcp_tools = os.getenv("CLAUDE_CODE_MCP_TOOLS", "0").lower() in ("1", "true", "yes")
        self.claude_code_mcp_url = os.getenv("CLAUDE_CODE_MCP_URL", "http://127.0.0.1:8766/mcp")
        # With working research tools, omit the glossary's "similar" bucket.
        self.research_replaces_similar = os.getenv("RESEARCH_REPLACES_SIMILAR", "1").lower() in ("1", "true", "yes")

        # Traditional → Simplified Chinese preprocessing (global default; per-book overrides via books.trad_to_simp)
        self.trad_to_simp = os.getenv("TRAD_TO_SIMP", "0").lower() in ("1", "true", "yes")

        # Reply-notification emails. Backend is EMAIL_BACKEND ("ses" | "postfix",
        # non-secret setting); SES credentials/region are secrets and live in .env.
        self.email_from = os.getenv("EMAIL_FROM", "")        # e.g. editor@boondollars.com
        self.site_base_url = os.getenv("SITE_BASE_URL", "")  # e.g. https://reader.boondollars.com
        self.email_backend = os.getenv("EMAIL_BACKEND", "ses")
        self.ses_region = os.getenv("SES_REGION", "us-east-2")
        self.ses_access_key = os.getenv("SES_ACCESS_KEY_ID", "")
        self.ses_secret_key = os.getenv("SES_SECRET_ACCESS_KEY", "")

        # S3-compatible object store for covers/illustrations/EPUBs — DigitalOcean
        # Spaces or Cloudflare R2 (OBJECT_STORE). Every key lives in .env only.
        # The spaces_* attribute names are kept for both providers so callers
        # never branch; see object_store_settings().
        for attr, value in object_store_settings().items():
            setattr(self, attr, value)

        # Translation settings (now per-provider via models.json)
        # Legacy fallback for MAX_CHARS env var if needed
        self._fallback_max_chars = int((os.getenv("MAX_CHARS") or "").strip() or "5000")

    def get_client(self, model_spec=None):
        """
        Return an appropriate provider based on model specification.
        
        Args:
            model_spec: String in format "provider:model" or just "model"
                        If not provided, uses translation_model
        
        Returns:
            tuple: (provider, model_name)
        """
        if model_spec is None:
            model_spec = self.translation_model
        
        # Parse provider and model
        provider, model_name = self.parse_model_spec(model_spec)
        
        # Create provider using factory
        try:
            provider_instance = create_provider(provider)
            return provider_instance, model_name
        except (ValueError, RuntimeError) as e:
            # Fallback error message with more context
            raise ValueError(f"Failed to create provider '{provider}' for model '{model_name}': {e}") from e
        
    def get_provider(self, model_spec=None):
        """
        Get provider instance for the specified model.
        
        Args:
            model_spec: String in format "provider:model" or just "model"
        
        Returns:
            ModelProvider instance
        """
        provider, _ = self.get_client(model_spec)
        return provider
    
    def parse_model_spec(self, model_spec):
        """
        Parse a model specification string.
        
        Args:
            model_spec: String in format "provider:model" or just "model"
        
        Returns:
            tuple: (provider, model_name)
        """
        if ":" in model_spec:
            provider, model_name = model_spec.split(":", 1)
        else:
            # Default to OpenAI if no provider specified
            provider = "oai"
            model_name = model_spec
            
        return provider.lower(), model_name
    
    def get_supported_providers(self):
        """Get list of supported providers."""
        return get_factory().get_supported_providers()
    
    def get_default_model(self, provider_name):
        """Get default model for a provider."""
        return get_factory().get_default_model(provider_name)
    
    def get_max_chars(self, model_spec=None):
        """
        Get the maximum character count for input chunks for the specified model.
        
        Args:
            model_spec: String in format "provider:model" or just "model"
                        If not provided, uses translation_model
        
        Returns:
            Maximum characters per chunk for the provider
        """
        try:
            provider_name, _ = self.parse_model_spec(model_spec or self.translation_model)
            max_chars = get_factory().get_max_chars(provider_name)
            if max_chars:
                return max_chars
        except (ValueError, RuntimeError):
            pass
        # Fallback to legacy MAX_CHARS environment variable
        return self._fallback_max_chars

