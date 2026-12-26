"use client";

import "@xyflow/react/dist/style.css";
import { Controls, MiniMap, ReactFlow, ReactFlowProvider } from "@xyflow/react";

import { DecisionList } from "@/features/tasks/dev/flows/DecisionList";
import { stateGrid } from "@/features/tasks/dev/flows/stateLayout";
import { CellCard, HeadCard } from "@/features/tasks/dev/flows/stateNodes";
import { DECISIONS, idOf } from "@/features/tasks/dev/flows/states";

const NODE_TYPES = { cell: CellCard, head: HeadCard };
const NODES = stateGrid();

/** Every kind of ask in every state it can be in: what is weak or missing, and what to do about it. */
export function StateBoard() {
  return (
    <ReactFlowProvider>
      <div className="flex h-full">
        <DecisionList />
        <div className="min-w-0 flex-1">
          <ReactFlow
            nodes={NODES}
            nodeTypes={NODE_TYPES}
            className="dark"
            minZoom={0.05}
            maxZoom={1.5}
            fitView
            fitViewOptions={{
              nodes: [{ id: idOf(DECISIONS[0]) }],
              maxZoom: 0.8,
            }}
            onlyRenderVisibleElements
            nodesConnectable={false}
            nodesDraggable={false}
            // Words in a note are marked with the mouse, not the board moved.
            noPanClassName="select-text"
            panOnScroll
          >
            <MiniMap pannable zoomable />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
      </div>
    </ReactFlowProvider>
  );
}
