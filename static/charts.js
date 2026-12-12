// Interactive charts (Chart.js). Data comes from the server as JSON.
var AMBER = '#f5a623', DARK = '#141414', GOLD = '#fbbf24', RED = '#dc2626', GRID = 'rgba(0,0,0,0.07)';
Chart.defaults.font.family = "'Segoe UI', system-ui, -apple-system, sans-serif";
Chart.defaults.font.size = 12;
Chart.defaults.color = '#52525b';

function occupantsChart(canvasId, d) {
    return new Chart(document.getElementById(canvasId), {
        data: {
            labels: d.occupants,
            datasets: [
                { type: 'bar', label: 'Avg kWh', data: d.avg_kwh, backgroundColor: 'rgba(245,166,35,0.85)', borderRadius: 6, order: 2 },
                { type: 'line', label: 'Trend', data: d.avg_kwh, borderColor: DARK, backgroundColor: DARK,
                  borderWidth: 2.5, pointRadius: 4, tension: 0.25, order: 1 }
            ]
        },
        options: {
            responsive: true,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { position: 'top', align: 'end', labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: { callbacks: {
                    title: function (items) { return items[0].label + ' occupant(s)'; },
                    label: function (c) { return c.dataset.label + ': ' + c.parsed.y.toFixed(1) + ' kWh'; }
                } }
            },
            scales: {
                x: { title: { display: true, text: 'Household occupants' }, grid: { display: false } },
                y: { title: { display: true, text: 'Consumption (kWh)' }, beginAtZero: true, grid: { color: GRID } }
            }
        }
    });
}

function factorChart(canvasId, d) {
    return new Chart(document.getElementById(canvasId), {
        type: 'doughnut',
        data: {
            labels: d.factor_labels,
            datasets: [{ data: d.factor_pct, backgroundColor: [AMBER, DARK, GOLD], borderColor: '#fff', borderWidth: 3 }]
        },
        options: {
            responsive: true,
            cutout: '62%',
            plugins: {
                legend: { position: 'bottom', labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: { callbacks: { label: function (c) { return c.label + ': ' + c.parsed + '% of impact'; } } }
            }
        }
    });
}

function predictionChart(canvasId, d) {
    var chart = new Chart(document.getElementById(canvasId), {
        type: 'scatter',
        data: {
            datasets: [
                { label: 'Dataset records', data: d.points, backgroundColor: 'rgba(245,166,35,0.45)', pointRadius: 3.5, order: 3 },
                { label: 'Regression fit', data: [], showLine: true, borderColor: DARK, borderDash: [7, 5],
                  borderWidth: 2.5, pointRadius: 0, order: 2 },
                { label: 'Your settings', data: [], backgroundColor: RED, borderColor: '#fff', borderWidth: 2,
                  pointRadius: 9, pointHoverRadius: 11, order: 1 }
            ]
        },
        options: {
            responsive: true,
            animation: { duration: 250 },
            plugins: {
                legend: { position: 'top', align: 'end', labels: { usePointStyle: true, boxWidth: 8 } },
                tooltip: { callbacks: { label: function (c) {
                    return c.dataset.label + ': ' + c.parsed.x.toFixed(1) + ' °C, ' + c.parsed.y.toFixed(1) + ' kWh';
                } } }
            },
            scales: {
                x: { type: 'linear', min: 22, max: 40, title: { display: true, text: 'Average temperature (°C)' }, grid: { color: GRID } },
                y: { title: { display: true, text: 'Consumption (kWh)' }, grid: { color: GRID } }
            }
        }
    });

    function estimate(temp, occ, app) {
        var c = d.coef;
        return Math.max(0, c[0] + c[1] * temp + c[2] * occ + c[3] * app);
    }

    // Redraw the regression line and the red marker from the current form values.
    chart.refresh = function (temp, occ, app) {
        chart.data.datasets[1].data = [{ x: 22, y: estimate(22, occ, app) }, { x: 40, y: estimate(40, occ, app) }];
        chart.data.datasets[2].data = [{ x: temp, y: estimate(temp, occ, app) }];
        chart.update();
    };
    chart.estimate = estimate;
    return chart;
}
