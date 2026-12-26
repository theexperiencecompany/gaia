"use client";

import "@xyflow/react/dist/style.css";
import { Controls, MiniMap, Panel, ReactFlow } from "@xyflow/react";
import { useMemo, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { DAYS } from "@/features/tasks/dev/flows/days";
import { boardOf } from "@/features/tasks/dev/flows/layout";
import { DayCard, MomentCard } from "@/features/tasks/dev/flows/nodes";

const NODE_TYPES = { day: DayCard, moment: MomentCard };

/** Every flow of Tasks as one board to walk around in: real screens, and an arrow for each thing you can do. */
export function FlowBoard() {
  const [dayId, setDayId] = useState<string | undefined>(DAYS[0].id);
  const { nodes, edges } = useMemo(
    () => boardOf(dayId ? DAYS.filter(({ id }) => id === dayId) : DAYS),
    [dayId],
  );
  return (
    <div className="h-full w-full bg-page">
      <ReactFlow
        key={dayId ?? "all"}
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        className="dark"
        minZoom={0.03}
        maxZoom={1.5}
        // One day opens large enough to read; everyone opens as an overview.
        fitView={dayId === undefined}
        defaultViewport={{ x: 40, y: 80, zoom: 0.6 }}
        onlyRenderVisibleElements
        nodesConnectable={false}
        nodesDraggable={false}
        // Words in a note are marked with the mouse, not the board moved.
        noPanClassName="select-text"
        panOnScroll
        selectionOnDrag={false}
        defaultEdgeOptions={{ style: { strokeWidth: 3 } }}
        proOptions={{ hideAttribution: false }}
      >
        <Panel position="top-left" className="flex flex-wrap gap-1.5">
          <GaiaButton
            size="sm"
            variant={dayId ? "default-soft" : "primary"}
            onPress={() => setDayId(undefined)}
          >
            Everyone
          </GaiaButton>
          {DAYS.map(({ id, person }) => (
            <GaiaButton
              key={id}
              size="sm"
              variant={id === dayId ? "primary" : "default-soft"}
              onPress={() => setDayId(id)}
            >
              {person.split(",")[0]}
            </GaiaButton>
          ))}
        </Panel>
        <MiniMap pannable zoomable />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
