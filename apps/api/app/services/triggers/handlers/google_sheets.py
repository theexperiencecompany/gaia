"""Google Sheets trigger handler with cascading dropdown support."""

import asyncio
from collections.abc import Sequence
from typing import Any, ClassVar, override

from composio.types import ToolExecutionResponse

from app.constants.log_tags import LogTag
from app.db.repositories.workflows import workflow_repository
from app.models.composio_schemas import (
    GoogleSheetsGetSheetNamesData,
    GoogleSheetsGetSheetNamesInput,
    GoogleSheetsNewRowPayload,
    GoogleSheetsNewSheetAddedPayload,
    GoogleSheetsSearchSpreadsheetsData,
    GoogleSheetsSearchSpreadsheetsInput,
)
from app.models.trigger_config import TriggerOption, TriggerOptionGroup, TriggerOptionsQuery
from app.models.trigger_configs import (
    GoogleSheetsNewRowConfig,
    GoogleSheetsNewSheetConfig,
)
from app.models.workflow_models import TriggerConfig, Workflow
from app.services.composio.composio_service import get_composio_service
from app.services.triggers.base import TriggerHandler
from app.utils.exceptions import TriggerRegistrationError
from shared.py.wide_events import log


class GoogleSheetsTriggerHandler(TriggerHandler):
    """Handler for Google Sheets triggers with multi-select support."""

    SUPPORTED_TRIGGERS: ClassVar[list[str]] = [
        "google_sheets_new_row",
        "google_sheets_new_sheet",
    ]

    SUPPORTED_EVENTS: ClassVar[set[str]] = {
        "GOOGLEDOCS_NEW_ROWS_TRIGGER",
        "GOOGLESHEETS_NEW_ROWS_TRIGGER",
        "GOOGLESHEETS_NEW_SHEET_ADDED_TRIGGER",
    }

    TRIGGER_TO_COMPOSIO: ClassVar[dict[str, str]] = {
        "google_sheets_new_row": "GOOGLESHEETS_NEW_ROWS_TRIGGER",
        "google_sheets_new_sheet": "GOOGLESHEETS_NEW_SHEET_ADDED_TRIGGER",
    }

    @property
    @override
    def trigger_names(self) -> list[str]:
        return self.SUPPORTED_TRIGGERS

    @property
    @override
    def event_types(self) -> set[str]:
        return self.SUPPORTED_EVENTS

    @override
    async def get_config_options(
        self, query: TriggerOptionsQuery
    ) -> Sequence[TriggerOption | TriggerOptionGroup]:
        """Get dynamic options for Google Sheets trigger config fields.

        spreadsheet_ids yields flat options; sheet_names yields one
        group per parent spreadsheet.
        """
        try:
            composio_service = get_composio_service()

            # Get spreadsheets list
            if query.field_name == "spreadsheet_ids":
                # Use LangChain wrapper pattern
                tool = composio_service.get_tool(
                    "GOOGLESHEETS_SEARCH_SPREADSHEETS",
                    user_id=query.user_id,
                )
                if not tool:
                    log.error(f"{LogTag.TRIGGER} Google Sheets search spreadsheets tool not found")
                    return list[TriggerOption]()

                # Invoke tool with typed input
                input_model = GoogleSheetsSearchSpreadsheetsInput(
                    maxResults=100,
                    createdAfter=None,
                    includeTrashed=None,
                    modifiedAfter=None,
                    orderBy=None,
                )
                result: ToolExecutionResponse = await asyncio.to_thread(
                    tool.invoke,
                    input_model.model_dump(exclude_none=True, by_alias=True),
                )

                # Check response status
                if not result["successful"]:
                    log.error(
                        f"{LogTag.TRIGGER} Google Sheets API error",
                        error=result["error"],
                        user_id=query.user_id,
                        integration_id=query.integration_id,
                    )
                    return list[TriggerOption]()

                # Extract and parse data
                data = GoogleSheetsSearchSpreadsheetsData.model_validate(result["data"])

                # Convert to options format with shared indicator
                options = []
                for sheet in data.spreadsheets:
                    if not sheet.id or not sheet.name:
                        continue

                    # Check if spreadsheet is shared (not owned by current user)
                    is_shared = sheet.shared or False
                    is_owned_by_me = any(o.me for o in sheet.owners) if sheet.owners else False

                    # Create label with shared indicator
                    label = sheet.name
                    if is_shared and not is_owned_by_me:
                        label = f"{sheet.name} (Shared)"

                    options.append(TriggerOption(value=sheet.id, label=label))

                log.info(
                    f"{LogTag.TRIGGER} Returning Google Sheets spreadsheet options",
                    options_count=len(options),
                )
                return options

            # Get sheets grouped by spreadsheet (cascading)
            if query.field_name == "sheet_names" and query.parent_ids:
                tool = composio_service.get_tool(
                    "GOOGLESHEETS_GET_SHEET_NAMES",
                    user_id=query.user_id,
                )
                if not tool:
                    log.error(f"{LogTag.TRIGGER} Google Sheets get sheet names tool not found")
                    return list[TriggerOption]()

                # Fetch sheet names for all spreadsheets in parallel
                async def fetch_sheets_for_spreadsheet(
                    spreadsheet_id: str,
                ) -> TriggerOptionGroup | None:
                    """Fetch sheet names for a single spreadsheet."""
                    input_model = GoogleSheetsGetSheetNamesInput(spreadsheet_id=spreadsheet_id)
                    sheets_result: ToolExecutionResponse = await asyncio.to_thread(
                        tool.invoke,
                        input_model.model_dump(exclude_none=True, by_alias=True),
                    )

                    if not sheets_result["successful"]:
                        log.error(
                            f"{LogTag.TRIGGER} Failed to get sheet names for",
                            spreadsheet_id=spreadsheet_id,
                            sheets_result_error=sheets_result["error"],
                        )
                        return None

                    sheet_data = GoogleSheetsGetSheetNamesData.model_validate(sheets_result["data"])
                    sheet_names = sheet_data.sheet_names

                    if not sheet_names:
                        return None

                    # Use spreadsheet_id as group name for now
                    return TriggerOptionGroup(
                        group=spreadsheet_id,
                        options=[
                            TriggerOption(value=f"{spreadsheet_id}::{name}", label=name)
                            for name in sheet_names
                            if name
                        ],
                    )

                # Run all fetches in parallel
                results = await asyncio.gather(
                    *[fetch_sheets_for_spreadsheet(sid) for sid in query.parent_ids],
                    return_exceptions=True,
                )

                # Filter out None/errors and collect results
                grouped_results = [r for r in results if isinstance(r, TriggerOptionGroup)]

                log.info(
                    f"{LogTag.TRIGGER} Returning grouped sheet options",
                    grouped_results_count=len(grouped_results),
                )
                return grouped_results

            return list[TriggerOption]()

        except Exception as e:
            log.error(
                f"{LogTag.TRIGGER} Failed to get Google Sheets options for",
                field_name=query.field_name,
                error=str(e),
                error_type=type(e).__name__,
                user_id=query.user_id,
                integration_id=query.integration_id,
            )
            return list[TriggerOption]()

    @override
    async def register(
        self,
        user_id: str,
        _owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Register Google Sheets triggers in parallel, rolling back all on any failure."""
        composio_slug = self.TRIGGER_TO_COMPOSIO.get(trigger_name)
        if not composio_slug:
            log.error(
                f"{LogTag.TRIGGER} Unknown Google Sheets trigger",
                trigger_name=trigger_name,
                user_id=user_id,
                owner_id=_owner_id,
            )
            raise TriggerRegistrationError(
                f"Unknown Google Sheets trigger: {trigger_name}",
                trigger_name,
            )

        trigger_data = trigger_config.trigger_data

        # Validate and narrow type based on trigger_name
        if trigger_name == "google_sheets_new_row":
            if not isinstance(trigger_data, GoogleSheetsNewRowConfig):
                raise TypeError(
                    f"Expected GoogleSheetsNewRowConfig for trigger '{trigger_name}', "
                    f"but got {type(trigger_data).__name__ if trigger_data else 'None'}"
                )
            spreadsheet_ids = trigger_data.spreadsheet_ids or []
            sheet_names = trigger_data.sheet_names or []
        elif trigger_name == "google_sheets_new_sheet":
            if not isinstance(trigger_data, GoogleSheetsNewSheetConfig):
                raise TypeError(
                    f"Expected GoogleSheetsNewSheetConfig for trigger '{trigger_name}', "
                    f"but got {type(trigger_data).__name__ if trigger_data else 'None'}"
                )
            spreadsheet_ids = trigger_data.spreadsheet_ids or []
            sheet_names = []
        else:
            raise TriggerRegistrationError(
                f"Unknown trigger name: {trigger_name}",
                trigger_name,
            )

        # Build list of trigger configs to register
        configs: list[dict[str, Any]] = []
        spreadsheets_to_monitor = spreadsheet_ids if spreadsheet_ids else [None]

        for spreadsheet_id in spreadsheets_to_monitor:
            if trigger_name == "google_sheets_new_row" and sheet_names:
                # sheet_names may contain composite keys (spreadsheet_id::sheet_name)
                for sheet_key in sheet_names:
                    if "::" in sheet_key:
                        key_spreadsheet_id, sheet_name = sheet_key.split("::", 1)
                        if spreadsheet_id and key_spreadsheet_id != spreadsheet_id:
                            continue
                    else:
                        sheet_name = sheet_key

                    config: dict[str, Any] = {}
                    if spreadsheet_id:
                        config["spreadsheet_id"] = spreadsheet_id
                    if sheet_name:
                        config["sheet_name"] = sheet_name
                    configs.append(config)
            else:
                config = {"spreadsheet_id": spreadsheet_id} if spreadsheet_id else {}
                configs.append(config)

        # Use the base class helper for parallel registration with rollback
        return await self._register_triggers_parallel(
            user_id=user_id,
            trigger_name=trigger_name,
            configs=configs,
            composio_slug=composio_slug,
        )

    @override
    async def find_workflows(
        self, event_type: str, trigger_id: str, data: dict[str, object]
    ) -> list[Workflow]:
        """Find workflows matching a Google Sheets trigger event."""
        log.set_ns("trigger", integration_id="google_sheets", trigger_type=event_type)
        try:
            # optional: validate payload if it's a new row event
            # Validate payload
            try:
                if "new_row" in event_type.lower():
                    GoogleSheetsNewRowPayload.model_validate(data)
                elif "new_sheet" in event_type.lower():
                    GoogleSheetsNewSheetAddedPayload.model_validate(data)
            except Exception as e:
                log.debug(
                    f"{LogTag.TRIGGER} Google Sheets payload validation failed",
                    error=str(e),
                    error_type=type(e).__name__,
                )

            workflows: list[Workflow] = []
            workflows.extend(await workflow_repository.find_active_by_composio_trigger(trigger_id))
            return workflows

        except Exception as e:
            log.error(
                f"{LogTag.TRIGGER} Error finding workflows for trigger",
                trigger_id=trigger_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return []


google_sheets_trigger_handler = GoogleSheetsTriggerHandler()
