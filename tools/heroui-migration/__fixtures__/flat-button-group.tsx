// v2 input for the codemod: the imports are the v2 packages the transform consumes.
// This file is parsed as source, never built with the app.
import { Button, ButtonGroup } from "@heroui/button";
import {
  Dropdown,
  DropdownItem,
  DropdownMenu,
  DropdownTrigger,
} from "@heroui/dropdown";
import { Tooltip } from "@heroui/tooltip";
import { ArrowDown01Icon } from "@icons";

const connect = () => undefined;

export const Demo = () => (
  <>
    <ButtonGroup variant="flat" color="primary" radius="full" fullWidth>
      <Button onPress={connect}>Connect</Button>
      <Button {...{ variant: "ghost" }}>Spread ghost</Button>
      <Dropdown>
        <DropdownTrigger>
          <Button isIconOnly>
            <ArrowDown01Icon />
          </Button>
        </DropdownTrigger>
        <DropdownMenu>
          <DropdownItem>
            <Button>Menu action</Button>
          </DropdownItem>
        </DropdownMenu>
      </Dropdown>
    </ButtonGroup>

    <ButtonGroup variant="flat" fullWidth>
      <Button color="danger">Disconnect</Button>
      <Tooltip content="Share">
        <Button color="default">Share</Button>
      </Tooltip>
      <Button variant="ghost">Cancel</Button>
      <Button variant="flat">Default flat</Button>
    </ButtonGroup>

    <ButtonGroup variant="flat" color="primary">
      <ButtonGroup variant="flat" color="danger">
        <Button variant="flat">Nested danger</Button>
      </ButtonGroup>
      <Button variant="flat">Outer primary</Button>
    </ButtonGroup>

    <ButtonGroup variant="flat" color="danger">
      <Button variant="light">Danger light</Button>
    </ButtonGroup>

    <Button variant="flat">Bare flat</Button>
    <Button variant="faded">Bare faded</Button>
    <Button color="primary" variant="flat">
      Bare primary flat
    </Button>
    <Button color="default">Bare default</Button>
    <Button variant="solid">Bare solid</Button>
    <Button color="warning">Bare warning</Button>
  </>
);
