"""The shape a published integration must have: name and description lengths, and at least one tool."""

from app.services.integrations.publish_validator import PublishIntegrationValidator


class TestPublishIntegrationValidator:
    def test_valid_integration_passes(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="My Tool", description="Does things", tools=[{"name": "do"}]
        )

        assert errors == []

    def test_name_too_short(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="ab", description=None, tools=[{"name": "do"}]
        )

        assert errors == ["Name must be at least 3 characters"]

    def test_name_too_long(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="x" * 101, description=None, tools=[{"name": "do"}]
        )

        assert errors == ["Name must be at most 100 characters"]

    def test_empty_name(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="", description=None, tools=[{"name": "do"}]
        )

        assert errors == ["Name must be at least 3 characters"]

    def test_description_too_long(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="Valid", description="y" * 501, tools=[{"name": "do"}]
        )

        assert errors == ["Description must be at most 500 characters"]

    def test_missing_tools(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="Valid", description=None, tools=[]
        )

        assert errors == ["Integration must have at least one tool to be published"]

    def test_errors_accumulate_in_order(self):
        errors = PublishIntegrationValidator.validate_for_publish(
            name="ab", description="y" * 501, tools=[]
        )

        assert errors == [
            "Name must be at least 3 characters",
            "Description must be at most 500 characters",
            "Integration must have at least one tool to be published",
        ]
