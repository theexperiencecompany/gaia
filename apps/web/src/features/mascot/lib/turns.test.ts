import { expect, it } from "vitest";
import { createTurns } from "./turns";

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

it("gives turns in order, and passes over one that left before its own came", async () => {
  const takeTurn = createTurns();
  const started: string[] = [];
  const [hero, left, photo] = ["hero", "left", "photo"].map((name) => {
    const turn = takeTurn();
    void turn.ready.then(() => started.push(name));
    return turn;
  });

  await settle();
  expect(started).toEqual(["hero"]);

  left.done();
  await settle();
  expect(started).toEqual(["hero"]);

  hero.done();
  await settle();
  expect(started).toEqual(["hero", "left", "photo"]);
  photo.done();
});
