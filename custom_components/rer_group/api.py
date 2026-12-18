import logging
import asyncio
import aiohttp

_LOGGER = logging.getLogger(__name__)

class RetimAPI:
    def __init__(self, email, password, session: aiohttp.ClientSession, base_url):
        self.email = email
        self.password = password
        self.session = session
        self.base_url = base_url
        self.auth_token = None
        self.headers = {"Accept": "application/json"} # Aceasta lipsea

    async def login(self) -> bool:
        """Autentificare și salvare token.

        Portalul răspunde cu HTTP 200 și la autentificare eșuată
        (ex. {"status": false, "passwordResetRequired": true, ...}),
        deci reușita înseamnă doar: am primit efectiv un token.
        """
        url = f"{self.base_url}/auth/login"
        payload = {"email": self.email, "password": self.password}
        self.auth_token = None
        self.headers.pop("Authorization", None)
        try:
            async with self.session.post(url, json=payload, timeout=10) as resp:
                if resp.status != 200:
                    _LOGGER.error("Login eșuat: HTTP %s", resp.status)
                    return False
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOGGER.error("Eroare de conexiune la login: %s", err)
            return False

        if not isinstance(data, dict):
            _LOGGER.error("Login eșuat: răspuns neașteptat de la portal")
            return False
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        token = (data.get("token") or data.get("access_token")
                 or inner.get("token") or inner.get("access_token"))
        if data.get("status") is False or not token:
            _LOGGER.error(
                "Login refuzat de portal%s: %s",
                " (portalul cere resetarea parolei)" if data.get("passwordResetRequired") else "",
                data.get("message") or data.get("error") or "fără token în răspuns",
            )
            return False

        self.auth_token = token
        # NU modificăm sesiunea comună a Home Assistant: cheia de acces
        # ar ajunge și la celelalte servicii. Cererile folosesc self.headers.
        self.headers["Authorization"] = f"Bearer {self.auth_token}"
        return True

    async def get_data(self):
        """Preia facturile, datele de utilizator și clienții."""
        try:
            # Reutilizăm logica de login dacă token-ul lipsește
            if not self.auth_token and not await self.login():
                raise RuntimeError("Autentificare eșuată la portal (verifică emailul și parola)")

            # Helper pentru request-uri
            async def fetch(endpoint):
                async def once():
                    async with self.session.get(f"{self.base_url}/{endpoint}", headers=self.headers) as resp:
                        return resp.status, await resp.json(content_type=None)

                status, data = await once()
                # Token expirat: portalul răspunde 401 sau 400 cu "needs a valid token"
                expired = status == 401 or (
                    isinstance(data, dict) and data.get("status") is False
                    and "token" in str(data.get("error") or data.get("message") or "").lower())
                if expired:
                    if not await self.login():
                        raise RuntimeError("Autentificare eșuată la portal")
                    status, data = await once()
                return data

            invoices = await fetch("invoices")
            user_info = await fetch("user")
            customers = await fetch("customers")

            return {
            "user": user_info,
            "invoices": invoices, # Acesta trebuie să fie răspunsul brut de la /api/invoices
            "customers": customers
            }
        except Exception as err:
            _LOGGER.error("Eroare la preluarea datelor: %s", err)
            raise