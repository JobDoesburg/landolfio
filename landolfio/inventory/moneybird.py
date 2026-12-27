from typing import Any, Dict

from moneybird.administration import get_moneybird_administration


class MoneybirdAssetService:
    LIST_TIMEOUT = (5, 60)

    def __init__(self):
        self.admin = get_moneybird_administration()

    def create_asset(
        self,
        name: str,
        ledger_account_id: int,
        purchase_value: float,
        start_date: str,
    ) -> Dict[str, Any]:
        """
        Create a new asset on Moneybird.

        Args:
            name: Asset name
            ledger_account_id: ID of the ledger account
            purchase_value: Purchase value
            start_date: Start date in YYYY-MM-DD format (used as purchase_date)

        Returns:
            Dict containing the created asset data
        """

        data = {
            "asset": {
                "name": name,
                "ledger_account_id": ledger_account_id,
                "purchase_date": start_date,
                "purchase_value": purchase_value,
                "value_change_plan_attributes": {
                    "lifespan_in_years": 30,
                    "residual_value": purchase_value,
                },
            }
        }

        return self.admin.post("assets", data)

    def get_asset_financial_info(self, asset_id: int) -> Dict[str, Any]:
        """
        Get current financial information of an asset from Moneybird.

        Args:
            asset_id: The asset ID

        Returns:
            Dict containing asset financial data including current value,
            depreciation info, and value change history
        """
        return self.admin.get(f"assets/{asset_id}")

    def delete_asset(self, asset_id: int) -> None:
        """Delete an asset from Moneybird."""
        self.admin.delete(f"assets/{asset_id}")

    def update_asset(
        self,
        asset_id: int,
        name: str = None,
        ledger_account_id: int = None,
        purchase_date: str = None,
        purchase_value: float = None,
    ) -> Dict[str, Any]:
        """
        Update an existing asset on Moneybird.

        Args:
            asset_id: The asset ID to update
            name: Asset name
            ledger_account_id: ID of the ledger account
            purchase_date: Purchase date in YYYY-MM-DD format
            purchase_value: Purchase value

        Returns:
            Dict containing the updated asset data
        """
        data = {"asset": {}}

        if name is not None:
            data["asset"]["name"] = name
        if ledger_account_id is not None:
            data["asset"]["ledger_account_id"] = ledger_account_id
        if purchase_date is not None:
            data["asset"]["purchase_date"] = purchase_date
        if purchase_value is not None:
            data["asset"]["purchase_value"] = purchase_value

        return self.admin.patch(f"assets/{asset_id}", data)

    def depreciate_asset(
        self, asset_id: int, date: str, description: str
    ) -> Dict[str, Any]:
        """
        Fully depreciate an asset, because it is out of use.

        This also creates a disposal, just like divesting an asset.
        """
        return self.admin.post(
            f"assets/{asset_id}/value_changes/full_depreciation",
            {"date": date, "description": description},
        )

    def divest_asset(
        self, asset_id: int, date: str, description: str
    ) -> Dict[str, Any]:
        """Take off the rest of the value of an asset, because it was sold."""
        return self.admin.post(
            f"assets/{asset_id}/value_changes/divestment",
            {"date": date, "description": description},
        )

    def list_assets(
        self, ledger_account_id: int = None, per_page: int = 100
    ) -> list[Dict[str, Any]]:
        """
        List all assets from Moneybird, optionally filtered by ledger account.

        Args:
            ledger_account_id: Filter by ledger account ID (optional)
            per_page: Results per page (max 100)

        Returns:
            List of asset dicts
        """
        params = {"per_page": per_page}
        if ledger_account_id:
            params["filter"] = f"ledger_account_id:{ledger_account_id}"

        assets = []
        page = 1

        while True:
            params["page"] = page
            response = self.admin.get(
                "assets", params=params, timeout=self.LIST_TIMEOUT
            )

            if not response:
                break

            assets.extend(response)

            # Check if there are more pages
            if len(response) < per_page:
                break

            page += 1

        return assets
