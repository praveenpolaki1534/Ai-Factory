import { beforeEach, describe, expect, it } from "vitest";

import { useOfficeUi } from "@/features/office/office-ui";

beforeEach(() => {
  useOfficeUi.setState({ selectedRole: null, department: "all", command: null });
});

describe("office selection", () => {
  it("opens an overview without sending the camera anywhere", () => {
    useOfficeUi.getState().select("backend_dev");
    expect(useOfficeUi.getState().selectedRole).toBe("backend_dev");
    expect(useOfficeUi.getState().command).toBeNull();
  });

  it("closes the overview when the same agent is clicked again", () => {
    const { toggleRole } = useOfficeUi.getState();
    toggleRole("backend_dev");
    expect(useOfficeUi.getState().selectedRole).toBe("backend_dev");
    toggleRole("testing");
    expect(useOfficeUi.getState().selectedRole).toBe("testing");
    toggleRole("testing");
    expect(useOfficeUi.getState().selectedRole).toBeNull();
    expect(useOfficeUi.getState().command).toBeNull();
  });

  it("fits the office back to the default view without closing the overview", () => {
    useOfficeUi.setState({ selectedRole: "architect", department: "testing" });
    useOfficeUi.getState().fitView();
    const state = useOfficeUi.getState();
    expect(state.command?.value).toEqual({ kind: "reset" });
    expect(state.department).toBe("all");
    expect(state.selectedRole).toBe("architect");
  });
});
