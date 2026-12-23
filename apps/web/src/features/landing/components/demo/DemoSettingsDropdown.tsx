"use client";

import { Dropdown, Header } from "@heroui/react";
import {
  AiBrain01Icon,
  BookBookmark02Icon,
  BookOpen02Icon,
  BubbleChatQuestionIcon,
  ChartLineData02Icon,
  CircleArrowUp02Icon,
  CloudDownloadIcon,
  CustomerService01Icon,
  DiscordIcon,
  GitPullRequestIcon,
  KeyboardIcon,
  Layers01Icon,
  Logout02Icon,
  MapsIcon,
  MessageMultiple02Icon,
  QuillWrite01Icon,
  Settings01Icon,
  SparklesIcon,
  TwitterIcon,
  UserCircleIcon,
  WhatsappIcon,
} from "@icons";
import { toneVariants } from "@shared/cards/tone";
import type React from "react";
import { overlayVariants } from "@/components/shared/controlVariants";
import { ChevronRight } from "@/components/shared/icons";
import { NestedMenuTooltip } from "@/features/settings/components/NestedMenuTooltip";
import { useNestedMenu } from "@/features/settings/hooks/useNestedMenu";

const ic = "h-4.5 w-4.5";

const noopAction = () => {
  /* demo menu items are non-functional on the landing page */
};

interface DemoSettingsDropdownProps {
  children: React.ReactNode;
  onOpenChange?: (open: boolean) => void;
}

export default function DemoSettingsDropdown({
  children,
  onOpenChange,
}: DemoSettingsDropdownProps) {
  const resourcesMenu = useNestedMenu();
  const supportMenu = useNestedMenu();
  const downloadMenu = useNestedMenu();

  const resourcesMenuItems = [
    {
      key: "documentation",
      label: "Documentation",
      icon: BookBookmark02Icon,
      action: noopAction,
    },
    {
      key: "changelog",
      label: "Changelog",
      icon: Layers01Icon,
      action: noopAction,
    },
    { key: "blog", label: "Blog", icon: QuillWrite01Icon, action: noopAction },
    { key: "roadmap", label: "Roadmap", icon: MapsIcon, action: noopAction },
  ];

  const supportMenuItems = [
    {
      key: "contact_support",
      label: "Contact Support",
      icon: BubbleChatQuestionIcon,
      action: noopAction,
    },
    {
      key: "feature_request",
      label: "Request a Feature",
      icon: GitPullRequestIcon,
      action: noopAction,
    },
  ];

  const downloadMenuItems = [
    { key: "macos", label: "macOS", action: noopAction },
    { key: "windows", label: "Windows", action: noopAction },
    { key: "linux", label: "Linux", action: noopAction },
  ];

  return (
    <>
      <Dropdown onOpenChange={onOpenChange}>
        <Dropdown.Trigger>{children}</Dropdown.Trigger>
        <Dropdown.Popover
          placement="right bottom"
          offset={21}
          className={overlayVariants({
            surface: "secondary",
            className: "shadow-floating",
          })}
        >
          <Dropdown.Menu aria-label="Settings">
            <Dropdown.Section>
              <Dropdown.Item id="upgrade" textValue="Subscribe to GAIA Pro">
                <CircleArrowUp02Icon
                  className={ic}
                  color="var(--color-accent)"
                />
                <span className="text-accent font-medium">
                  Subscribe to GAIA Pro
                </span>
              </Dropdown.Item>
            </Dropdown.Section>

            <Dropdown.Section>
              <Header>Settings</Header>
              <Dropdown.Item
                id="profile"
                textValue="Profile Card"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <SparklesIcon className={ic} />
                Profile Card
              </Dropdown.Item>
              <Dropdown.Item
                id="account"
                textValue="Account"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <UserCircleIcon className={ic} />
                Account
              </Dropdown.Item>
              <Dropdown.Item
                id="usage"
                textValue="Usage"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <ChartLineData02Icon className={ic} />
                Usage
              </Dropdown.Item>
              <Dropdown.Item
                id="preferences"
                textValue="Preferences"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <MessageMultiple02Icon className={ic} />
                Preferences
              </Dropdown.Item>
              <Dropdown.Item
                id="memory"
                textValue="Memories"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <AiBrain01Icon className={ic} />
                Memories
              </Dropdown.Item>
              <Dropdown.Item
                id="shortcuts"
                textValue="Keyboard Shortcuts"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <KeyboardIcon className={ic} />
                Keyboard Shortcuts
              </Dropdown.Item>
            </Dropdown.Section>

            <Dropdown.Section>
              <Header>Community</Header>
              <Dropdown.Item
                id="twitter"
                textValue="Follow Us"
                className={toneVariants({
                  brand: "x",
                  className: "transition",
                })}
              >
                <TwitterIcon className={ic} />
                Follow Us
              </Dropdown.Item>
              <Dropdown.Item
                id="discord"
                textValue="Join Discord"
                className={toneVariants({
                  brand: "discord",
                  className: "transition",
                })}
              >
                <DiscordIcon className={ic} />
                Join Discord
              </Dropdown.Item>
              <Dropdown.Item
                id="whatsapp"
                textValue="Join WhatsApp"
                className={toneVariants({
                  brand: "whatsapp",
                  className: "transition",
                })}
              >
                <WhatsappIcon className={ic} />
                Join WhatsApp
              </Dropdown.Item>
            </Dropdown.Section>

            <Dropdown.Section>
              <Dropdown.Item
                id="download"
                textValue="Download for Desktop"
                className={toneVariants({ tone: "muted", interactive: true })}
                onMouseEnter={downloadMenu.handleMouseEnter}
                onMouseLeave={downloadMenu.handleMouseLeave}
              >
                <CloudDownloadIcon className={ic} />
                Download for Desktop
                <ChevronRight className="ml-auto h-4 w-4 text-ink-faint" />
              </Dropdown.Item>
              <Dropdown.Item
                id="resources"
                textValue="Resources"
                className={toneVariants({ tone: "muted", interactive: true })}
                onMouseEnter={resourcesMenu.handleMouseEnter}
                onMouseLeave={resourcesMenu.handleMouseLeave}
              >
                <BookOpen02Icon className={ic} />
                Resources
                <ChevronRight className="ml-auto h-4 w-4 text-ink-faint" />
              </Dropdown.Item>
              <Dropdown.Item
                id="support"
                textValue="Support"
                className={toneVariants({ tone: "muted", interactive: true })}
                onMouseEnter={supportMenu.handleMouseEnter}
                onMouseLeave={supportMenu.handleMouseLeave}
              >
                <CustomerService01Icon className={ic} />
                Support
                <ChevronRight className="ml-auto h-4 w-4 text-ink-faint" />
              </Dropdown.Item>
              <Dropdown.Item
                id="settings"
                textValue="Settings"
                className={toneVariants({ tone: "muted", interactive: true })}
              >
                <Settings01Icon className={ic} />
                Settings
              </Dropdown.Item>
              <Dropdown.Item id="logout" textValue="Sign Out" variant="danger">
                <Logout02Icon className={ic} />
                Sign Out
              </Dropdown.Item>
            </Dropdown.Section>
          </Dropdown.Menu>
        </Dropdown.Popover>
      </Dropdown>

      <NestedMenuTooltip
        isOpen={resourcesMenu.isOpen}
        onOpenChange={resourcesMenu.setIsOpen}
        itemRef={resourcesMenu.itemRef}
        menuItems={resourcesMenuItems}
        iconClasses={ic}
      />

      <NestedMenuTooltip
        isOpen={supportMenu.isOpen}
        onOpenChange={supportMenu.setIsOpen}
        itemRef={supportMenu.itemRef}
        menuItems={supportMenuItems}
        iconClasses={ic}
      />

      <NestedMenuTooltip
        isOpen={downloadMenu.isOpen}
        onOpenChange={downloadMenu.setIsOpen}
        itemRef={downloadMenu.itemRef}
        menuItems={downloadMenuItems}
        iconClasses={ic}
      />
    </>
  );
}
