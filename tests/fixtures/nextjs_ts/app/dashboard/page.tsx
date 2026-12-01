"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";

export default function DashboardPage() {
  const [items, setItems] = useState([]);
  useEffect(() => {
    fetch("/api/products").then((r) => r.json()).then(setItems);
  }, []);
  return (
    <section>
      <h1>Dashboard ({items.length})</h1>
      <Button onClick={() => fetch(`/api/products/${1}`, { method: "DELETE" })}>Delete first</Button>
    </section>
  );
}
