import React, { useEffect, useRef } from "react";
import * as echarts from "echarts";

interface Props {
  partition: Array<{
    id: string;
    label: string;
    color: string;
    hogares: number;
    personas: number;
    bruto_hogares: number;
  }>;
  theme: "dark" | "light";
}

export const RadarChart: React.FC<Props> = ({ partition, theme }) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    if (!chartRef.current) {
      chartRef.current = echarts.init(ref.current);
    }
    const ch = chartRef.current;
    const textColor = theme === "dark" ? "#cbd5e1" : "#1e293b";
    ch.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
      },
      grid: { left: 10, right: 18, top: 14, bottom: 16, containLabel: true },
      xAxis: {
        type: "value",
        axisLabel: { color: textColor, fontSize: 10 },
        splitLine: { lineStyle: { color: theme === "dark" ? "#1e293b" : "#e2e8f0" } },
      },
      yAxis: {
        type: "category",
        data: partition.map((p) => p.label),
        axisLabel: { color: textColor, fontSize: 10 },
      },
      series: [
        {
          name: "Hogares Únicos",
          type: "bar",
          data: partition.map((p) => ({ value: p.hogares, itemStyle: { color: p.color } })),
          barMaxWidth: 18,
          label: { show: true, position: "right", color: textColor, fontSize: 10 },
        },
      ],
    });
    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
    };
  }, [partition, theme]);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  return <div ref={ref} className="w-full h-36" />;
};
