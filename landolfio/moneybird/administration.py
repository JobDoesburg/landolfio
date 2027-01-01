"""
The MoneyBird API.

This code is largely based on moneybird-python by Jan-Jelle Kester,
licensed under the MIT license. The source code of moneybird-python
can be found on GitHub: https://github.com/jjkester/moneybird-python.
"""

import json
import logging
from abc import ABC, abstractmethod
from functools import reduce
from typing import Type, Union
from urllib.parse import urljoin

import requests
from django.utils import timezone
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from moneybird.settings import settings


class Administration(ABC):
    """A MoneyBird administration."""

    administration_id = None

    def __init__(self, administration_id: int):
        self.administration_id = administration_id

    @abstractmethod
    def get(self, resource_path: str, params: dict = None, timeout=None):
        """Do a GET on the Moneybird administration."""

    @abstractmethod
    def post(self, resource_path: str, data: dict, timeout=None):
        """Do a POST request on the Moneybird administration."""

    @abstractmethod
    def patch(self, resource_path: str, data: dict):
        """Do a PATCH request on the Moneybird administration."""

    @abstractmethod
    def delete(self, resource_path: str, data: dict = None):
        """Do a DELETE request on the Moneybird administration."""

    @abstractmethod
    def download(self, resource_path: str) -> bytes:
        """Get the content of a file on the Moneybird administration."""

    @abstractmethod
    def upload(self, resource_path: str, file: tuple):
        """Send a file, as its name and content, to the Moneybird administration."""

    class InvalidResourcePath(Exception):
        """The given resource path is invalid."""

    class Error(Exception):
        """An exception that can be thrown while using the administration."""

        def __init__(self, status_code: int, description: str = None):
            """Create a new administration error."""
            self.description = description
            msg = f"API error {status_code}"
            if description:
                msg += f": {description}"

            super().__init__(msg)

    class Unauthorized(Error):
        """The client has insufficient authorization."""

    class NotFound(Error):
        """The client requested a resource that could not be found."""

    class InvalidData(Error):
        """The client sent invalid data."""

    class Throttled(Error):
        """The client sent too many requests."""

    class ServerError(Error):
        """An error happened on the server."""

    class ConnectionError(Error):
        """The server could not be reached."""

        def __init__(self, description: str = None):
            self.description = description
            msg = "Connection error"
            if description:
                msg += f": {description}"
            Exception.__init__(self, msg)

    @abstractmethod
    def _create_session(self) -> requests.Session:
        """Create a new session."""

    def _build_url(self, resource_path: str) -> str:
        if resource_path.startswith("/"):
            raise Administration.InvalidResourcePath(
                "The resource path must not start with a slash."
            )

        api_base_url = "https://moneybird.com/api/v2/"
        url_parts = [
            api_base_url,
            f"{self.administration_id}/",
            f"{resource_path}.json",
        ]
        return reduce(urljoin, url_parts)

    def _process_response(self, response: requests.Response) -> Union[dict, None]:
        logging.debug(f"Response {response.status_code}: {response.text}")

        if response.next:
            logging.debug(f"Received paginated response: {response.next}")

        good_codes = {200, 201, 204}
        bad_codes: dict[int, Type[Administration.Error]] = {
            400: Administration.InvalidData,
            401: Administration.Unauthorized,
            403: Administration.Unauthorized,
            404: Administration.NotFound,
            406: Administration.InvalidData,
            422: Administration.InvalidData,
            429: Administration.Throttled,
            500: Administration.ServerError,
        }

        code = response.status_code

        # pylint: disable=consider-iterating-dictionary
        code_is_known: bool = code in good_codes | bad_codes.keys()

        if not code_is_known and code >= 500:
            raise Administration.ServerError(code)

        if not code_is_known:
            logging.warning(f"Unknown response code {code}")
            raise Administration.Error(
                code, "API response contained unknown status code"
            )

        if code in bad_codes:
            error = bad_codes[code]
            if error == Administration.Throttled:
                throttled_retry_after = response.headers.get("Retry-After")
                error_description = f"Retry after {timezone.datetime.fromtimestamp(float(throttled_retry_after)):'%Y-%m-%d %H:%M:%S'}"
            else:
                try:
                    error_description = response.json()["error"]
                except (AttributeError, TypeError, KeyError, ValueError):
                    error_description = None

            logging.warning(f"API error {code}: {error_description}")

            raise error(code, error_description)

        if code == 204:
            return {}

        if response.text == "200":
            return {}

        return response.json()


class HttpsAdministration(Administration):
    """The HTTPS implementation of the MoneyBird Administration interface."""

    timeout = (5, 15)
    file_timeout = (5, 60)

    def __init__(self, key, administration_id: int):
        """Create a new MoneyBird administration connection."""
        super().__init__(administration_id)
        self.key = key
        self.session = self._create_session()

    def _create_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"Authorization": f"Bearer {self.key}"})
        retry = Retry(
            total=2,
            backoff_factor=0.5,
            status_forcelist=[502, 503, 504],
            allowed_methods=["GET"],
            raise_on_status=False,
            # Moneybird gives a timestamp here, which urllib3 reads as seconds
            respect_retry_after_header=False,
        )
        session.mount("https://", HTTPAdapter(max_retries=retry))
        return session

    def _request(self, method: str, url: str, timeout=None, **kwargs):
        try:
            return getattr(self.session, method)(
                url, timeout=timeout or self.timeout, **kwargs
            )
        except requests.RequestException as e:
            raise Administration.ConnectionError(str(e)) from e

    def get(self, resource_path: str, params: dict = None, timeout=None):
        """Do a GET on the Moneybird administration."""
        url = self._build_url(resource_path)
        logging.debug(f"GET {url} {params}")
        response = self._request("get", url, params=params, timeout=timeout)
        return self._process_response(response)

    def post(self, resource_path: str, data: dict, timeout=None):
        """Do a POST request on the Moneybird administration."""
        url = self._build_url(resource_path)
        data = json.dumps(data)
        logging.debug(f"POST {url} with {data}")
        response = self._request("post", url, data=data, timeout=timeout)
        return self._process_response(response)

    def patch(self, resource_path: str, data: dict):
        """Do a PATCH request on the Moneybird administration."""
        url = self._build_url(resource_path)
        data = json.dumps(data)
        logging.debug(f"PATCH {url} with {data}")
        response = self._request("patch", url, data=data)
        return self._process_response(response)

    def delete(self, resource_path: str, data: dict = None):
        """Do a DELETE on the Moneybird administration."""
        url = self._build_url(resource_path)
        logging.debug(f"DELETE {url}")
        body = {} if data is None else {"data": json.dumps(data)}
        response = self._request("delete", url, **body)
        return self._process_response(response)

    def download(self, resource_path: str) -> bytes:
        """Get the content of a file, which Moneybird redirects to."""
        url = self._build_url(resource_path)
        logging.debug(f"GET {url}")
        response = self._request("get", url, timeout=self.file_timeout)
        if response.status_code != 200:
            self._process_response(response)
        return response.content

    def upload(self, resource_path: str, file: tuple):
        """Send a file, as its name and content."""
        url = self._build_url(resource_path)
        logging.debug(f"POST {url} with {file[0]}")
        response = self._request(
            "post", url, files={"file": file}, timeout=self.file_timeout
        )
        return self._process_response(response)


class MoneybirdNotConfiguredError(RuntimeError):
    pass


def get_moneybird_administration():
    if settings.MONEYBIRD_ADMINISTRATION_ID and settings.MONEYBIRD_API_KEY:
        return HttpsAdministration(
            settings.MONEYBIRD_API_KEY, settings.MONEYBIRD_ADMINISTRATION_ID
        )
    raise MoneybirdNotConfiguredError()
