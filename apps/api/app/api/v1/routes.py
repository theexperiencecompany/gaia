"""
GAIA API v1 package.

This package contains the API routes and dependencies for version 1 of the GAIA API.
"""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    approvals,
    ask_faces,
    ask_files,
    ask_link,
    ask_times,
    auth_local,
    blob,
    bot,
    bot_cards,
    bot_conversations,
    bot_delivery_failures,
    bot_links,
    briefings,
    broadcasts,
    browser,
    browser_live_view,
    calendar,
    connected_apps,
    conversations,
    desktop,
    device,
    device_ws,
    email_code_login,
    features,
    feedback,
    file,
    first_steps,
    image,
    inbox,
    instructions,
    lab_events,
    link_content,
    link_preview,
    mail,
    mcp,
    mcp_proxy,
    members,
    memory,
    mobile_auth,
    models,
    moment,
    notes,
    notification,
    nurture,
    oauth,
    onboarding,
    openui_artifacts,
    payments,
    platform_auth,
    platform_links,
    sandbox_execute,
    search,
    sessions,
    setup,
    setup_composio,
    setup_composio_toolkits,
    shares,
    short_links,
    skills,
    support,
    task_templates,
    tasks,
    tools,
    triggers,
    usage,
    user,
    user_deletion,
    voice,
    webhook_composio,
    webhook_tasks,
    websocket,
)
from app.api.v1.endpoints.integrations import router as integrations_router
from app.config.settings import settings

router = APIRouter()

router.include_router(voice.router, tags=["Voice"])
router.include_router(browser.router)
router.include_router(browser_live_view.router)
router.include_router(desktop.router)
router.include_router(device.router)
router.include_router(device_ws.router)
router.include_router(approvals.router, tags=["Approvals"])
router.include_router(conversations.router, tags=["Conversations"])
router.include_router(sessions.router)
router.include_router(shares.router, tags=["Shares"])
router.include_router(feedback.router, tags=["Feedback"])
router.include_router(image.router, tags=["Image"])
router.include_router(sandbox_execute.router)
router.include_router(lab_events.router)
router.include_router(search.router, tags=["Search"])
router.include_router(link_preview.router, tags=["Search"])
router.include_router(calendar.router, tags=["Calendar"])
router.include_router(connected_apps.router, tags=["Connected Apps"])
router.include_router(notes.router, tags=["Notes/Memories"])
router.include_router(memory.router, tags=["Memory"], prefix="/memory")
router.include_router(oauth.router, prefix="/oauth", tags=["OAuth"])
router.include_router(email_code_login.router, prefix="/oauth", tags=["OAuth"])
router.include_router(mobile_auth.router, tags=["Mobile Auth"])
# Hosted production mounts none of these: it exposes no password registration,
# no instance membership, and no runtime credential store.
if settings.deployment.local_auth:
    router.include_router(auth_local.router, prefix="/auth", tags=["Auth"])
    router.include_router(members.router, prefix="/members", tags=["Members"])
if settings.deployment.runtime_credentials:
    router.include_router(setup.router, prefix="/setup", tags=["Setup"])
    router.include_router(setup_composio.router, prefix="/setup", tags=["Setup"])
if settings.deployment.instance_toolkits:
    router.include_router(setup_composio_toolkits.router, prefix="/setup", tags=["Setup"])
router.include_router(integrations_router, prefix="/integrations", tags=["Integrations"])
router.include_router(mcp.router, prefix="/mcp", tags=["MCP"])
router.include_router(mcp_proxy.router, prefix="/mcp", tags=["MCP"])
router.include_router(onboarding.router, prefix="/onboarding", tags=["Onboarding"])
router.include_router(user.router, prefix="/user", tags=["User"])
router.include_router(user_deletion.router, prefix="/user", tags=["User"])
router.include_router(first_steps.router)
router.include_router(moment.router)
router.include_router(features.router, prefix="/features", tags=["Features"])
router.include_router(mail.router, tags=["Mail"])
router.include_router(file.router, tags=["File"])
router.include_router(blob.router, tags=["Blob"])
router.include_router(notification.router, tags=["Notification"])
router.include_router(nurture.router)
router.include_router(broadcasts.router)
router.include_router(websocket.router, tags=["WebSocket"])
router.include_router(webhook_composio.router, tags=["Composio Webhook"])
router.include_router(webhook_tasks.router, tags=["Tasks"])
router.include_router(briefings.router, tags=["Briefings"])
router.include_router(tasks.router, tags=["Tasks"])
router.include_router(ask_link.router, tags=["Tasks"])
router.include_router(ask_files.router, tags=["Tasks"])
router.include_router(ask_faces.router, tags=["Tasks"])
router.include_router(ask_times.router, tags=["Tasks"])
router.include_router(inbox.router, tags=["Tasks"])
router.include_router(task_templates.router, tags=["Tasks"])
router.include_router(triggers.router, tags=["Triggers"])
router.include_router(short_links.router)
router.include_router(link_content.router)
router.include_router(openui_artifacts.router)
router.include_router(skills.router, tags=["Skills"])
router.include_router(instructions.router, tags=["Instructions"])
router.include_router(support.router, tags=["Support"])
router.include_router(payments.router, prefix="/payments", tags=["Payments"])
router.include_router(usage.router, tags=["Usage"])
router.include_router(tools.router, tags=["Tools"])
router.include_router(models.router, tags=["Models"])
router.include_router(bot.router, prefix="/bot", tags=["Bot"])
# Same prefix as bot.router above: the platform-linking routes live in their
# own module but are part of the same public /api/v1/bot surface.
router.include_router(bot_links.router, prefix="/bot", tags=["Bot"])
router.include_router(bot_delivery_failures.router, prefix="/bot", tags=["Bot"])
router.include_router(bot_conversations.router, prefix="/bot", tags=["Bot"])
router.include_router(bot_cards.router, prefix="/bot", tags=["Bot"])
router.include_router(platform_auth.router, prefix="/platform-auth", tags=["Platform Auth"])
router.include_router(platform_links.router, prefix="/platform-links", tags=["Platform Links"])
