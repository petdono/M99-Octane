// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QComboBox>
#include <QFile>
#include <QFileDialog>
#include <QFormLayout>
#include <QGridLayout>
#include <QGroupBox>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QSaveFile>
#include <QScrollArea>
#include <QSpinBox>

#include <algorithm>
#include <array>
#include <cstdint>
#include <functional>
#include <utility>

namespace octane {
struct Choice
{
    int value;
    std::uint8_t code;
};
constexpr std::array<Choice, 12> dpi_choices{{
    {250, 1}, {500, 2}, {750, 3}, {1000, 4}, {1250, 5}, {1500, 6},
    {1750, 7}, {2000, 8}, {2500, 0x45}, {3000, 0x46}, {3500, 0x47}, {4000, 0x48}
}};
constexpr std::array<Choice, 4> rate_choices{{{125, 8}, {250, 4}, {500, 2}, {1000, 1}}};
constexpr std::array<int, 8> default_stages{{500, 750, 1000, 1500, 2000, 4000, 2000, 2000}};
constexpr int min_fps = 1;
constexpr int max_fps = 120;
constexpr int default_fps = 60;

enum class Action { Refresh, SetStage, SetTable, SetRate };

struct Request
{
    Action action;
    int stage = 1;
    int count = 6;
    std::array<std::uint8_t, 8> dpi{};
    std::uint8_t rate = 1;
};

struct State
{
    int stage = 0;
    int rate_code = 0;
};

class Page : public QScrollArea
{
public:
    Page(int fps, std::function<void(Request)> submit, std::function<void(int)> save_fps)
        : submit(std::move(submit))
    {
        auto* content = new QWidget;
        setWidget(content);
        setWidgetResizable(true);
        setFrameShape(QFrame::NoFrame);
        auto* layout = new QVBoxLayout(content);
        auto* header = new QHBoxLayout;
        auto* title = new QLabel(tr("M99 Octane"));
        QFont heading = title->font();
        heading.setBold(true);
        heading.setPointSize(heading.pointSize() + 4);
        title->setFont(heading);
        header->addWidget(title);
        header->addStretch();
        refresh = button(tr("Refresh"), [this] { this->submit({Action::Refresh}); });
        header->addWidget(refresh);
        layout->addLayout(header);

        live = new QLabel;
        live->setWordWrap(true);
        layout->addWidget(live);
        status = new QLabel;
        status->setWordWrap(true);
        status->setAccessibleName(tr("M99 status"));
        layout->addWidget(status);

        auto* columns = new QGridLayout;
        columns->setColumnStretch(0, 3);
        columns->setColumnStretch(1, 2);
        layout->addLayout(columns);

        auto* sensitivity = new QGroupBox(tr("Sensitivity"));
        auto* dpi = new QVBoxLayout(sensitivity);
        auto* form = new QFormLayout;
        stage_count = new QSpinBox;
        stage_count->setRange(1, int(stages.size()));
        stage_count->setValue(6);
        form->addRow(tr("Stage count"), stage_count);
        active_stage = new QSpinBox;
        active_stage->setRange(1, int(stages.size()));
        form->addRow(tr("Active stage"), active_stage);
        dpi->addLayout(form);

        auto* values = new QGridLayout;
        for(size_t i = 0; i < stages.size(); ++i)
        {
            stages[i] = new QComboBox;
            fill(stages[i], dpi_choices, default_stages[i]);
            int row = int(i / 2);
            int column = int(i % 2) * 2;
            auto* label = new QLabel(tr("Stage %1").arg(i + 1));
            label->setBuddy(stages[i]);
            values->addWidget(label, row, column);
            values->addWidget(stages[i], row, column + 1);
        }
        dpi->addLayout(values);
        connect(stage_count, &QSpinBox::valueChanged, this, [this] { sync_stage_fields(); });
        sync_stage_fields();
        auto* draft_note = new QLabel(tr("The DPI table is a local draft and starts with factory values."));
        draft_note->setWordWrap(true);
        dpi->addWidget(draft_note);
        auto* dpi_actions = new QHBoxLayout;
        set_stage = button(tr("Select active stage"), [this] {
            Request request{Action::SetStage};
            request.stage = active_stage->value();
            this->submit(request);
        });
        set_table = button(tr("Apply DPI table"), [this] {
            Request request{Action::SetTable};
            request.count = stage_count->value();
            request.stage = std::min(active_stage->value(), request.count);
            request.dpi.fill(0x80);
            for(int i = 0; i < request.count; ++i)
                request.dpi[i] = std::uint8_t(stages[i]->currentData(Qt::UserRole + 1).toInt());
            this->submit(request);
        });
        dpi_actions->addWidget(set_stage);
        dpi_actions->addWidget(set_table);
        dpi->addLayout(dpi_actions);
        auto* draft_actions = new QHBoxLayout;
        draft_actions->addWidget(button(tr("Load draft…"), [this] { load_draft(); }));
        draft_actions->addWidget(button(tr("Save draft…"), [this] { save_draft(); }));
        dpi->addLayout(draft_actions);
        dpi->addStretch();
        columns->addWidget(sensitivity, 0, 0, 3, 1);

        auto* polling = new QGroupBox(tr("USB polling"));
        auto* polling_form = new QFormLayout(polling);
        polling_rate = new QComboBox;
        fill(polling_rate, rate_choices, 1000);
        polling_form->addRow(tr("Rate (Hz)"), polling_rate);
        set_rate = button(tr("Apply polling rate"), [this] {
            Request request{Action::SetRate};
            request.rate = std::uint8_t(polling_rate->currentData(Qt::UserRole + 1).toInt());
            this->submit(request);
        });
        polling_form->addRow(set_rate);
        columns->addWidget(polling, 0, 1);

        auto* lighting = new QGroupBox(tr("RGB streaming"));
        auto* lighting_form = new QFormLayout(lighting);
        auto* limit = new QSpinBox;
        limit->setRange(min_fps, max_fps);
        limit->setValue(fps);
        limit->setKeyboardTracking(false);
        lighting_form->addRow(tr("Maximum FPS"), limit);
        auto* note = new QLabel(tr("Limits RGB updates to the M99. Pick colors and effects in OpenRGB."));
        note->setWordWrap(true);
        lighting_form->addRow(note);
        connect(limit, &QSpinBox::valueChanged, this, std::move(save_fps));
        columns->addWidget(lighting, 1, 1);

        auto* buttons = new QGroupBox(tr("Factory button assignments"));
        auto* assignments = new QGridLayout(buttons);
        const std::array<const char*, 7> names{
            QT_TR_NOOP("Left click"), QT_TR_NOOP("Right click"), QT_TR_NOOP("Wheel click"),
            QT_TR_NOOP("Forward"), QT_TR_NOOP("Back"), QT_TR_NOOP("DPI up"), QT_TR_NOOP("DPI down")
        };
        for(size_t i = 0; i < names.size(); ++i)
        {
            auto* assignment = new QLabel(tr("%1. %2").arg(i + 1).arg(tr(names[i])));
            assignments->addWidget(assignment, int(i / 2), int(i % 2));
        }
        columns->addWidget(buttons, 2, 1);
        layout->addStretch();
    }

    void set_available(bool available, bool busy)
    {
        refresh->setEnabled(!busy);
        set_rate->setEnabled(available && !busy);
        set_stage->setEnabled(available && !busy);
        set_table->setEnabled(available && !busy);
    }

    void show_state(State state, size_t groups, bool update_rate, bool update_stage)
    {
        QString rate = tr("raw code %1").arg(state.rate_code);
        for(const auto& entry : rate_choices)
        {
            if(entry.code != state.rate_code) continue;
            rate = tr("%1 Hz").arg(entry.value);
            if(update_rate) polling_rate->setCurrentIndex(polling_rate->findData(entry.value));
        }
        if(update_stage && state.stage >= 1 && state.stage <= active_stage->maximum())
            active_stage->setValue(state.stage);
        QString lighting = groups > 0 ? tr("%1 RGB groups").arg(groups) : tr("Direct PWM firmware required for RGB");
        live->setText(tr("Connected · Active DPI stage %1 · Polling %2 · %3").arg(state.stage).arg(rate, lighting));
    }

    void show_disconnected() { live->setText(tr("M99 unavailable")); }
    void show_status(const QString& message) { status->setText(message); }

private:
    template<size_t N>
    static void fill(QComboBox* field, const std::array<Choice, N>& choices, int selected)
    {
        for(const auto& entry : choices)
        {
            field->addItem(QString::number(entry.value), entry.value);
            field->setItemData(field->count() - 1, int(entry.code), Qt::UserRole + 1);
        }
        field->setCurrentIndex(field->findData(selected));
    }

    QPushButton* button(const QString& label, std::function<void()> action)
    {
        auto* item = new QPushButton(label);
        connect(item, &QPushButton::clicked, this, std::move(action));
        return item;
    }

    void sync_stage_fields()
    {
        for(size_t i = 0; i < stages.size(); ++i)
            stages[i]->setEnabled(i < size_t(stage_count->value()));
    }

    void load_draft()
    {
        const QString path = QFileDialog::getOpenFileName(this, tr("Load Octane draft"), {}, tr("Octane drafts (*.json)"));
        if(path.isEmpty()) return;
        QFile file(path);
        if(!file.open(QIODevice::ReadOnly))
        {
            show_status(file.errorString());
            return;
        }
        const auto draft = QJsonDocument::fromJson(file.readAll()).object();
        const int count = draft.value("count").toInt();
        const int rate_index = polling_rate->findData(draft.value("rate").toInt());
        const auto values = draft.value("stages").toArray();
        if(count < 1 || count > int(stages.size()) || rate_index < 0 || values.size() != int(stages.size()))
        {
            show_status(tr("Invalid Octane draft. Use one to eight active stages and eight supported DPI values."));
            return;
        }
        std::array<int, 8> selections{};
        for(size_t i = 0; i < stages.size(); ++i)
        {
            selections[i] = stages[i]->findData(values[int(i)].toInt());
            if(selections[i] >= 0) continue;
            show_status(tr("Unsupported DPI in stage %1.").arg(i + 1));
            return;
        }
        stage_count->setValue(count);
        polling_rate->setCurrentIndex(rate_index);
        for(size_t i = 0; i < stages.size(); ++i) stages[i]->setCurrentIndex(selections[i]);
        show_status(tr("Draft loaded. Apply the settings you want to write."));
    }

    void save_draft()
    {
        QString path = QFileDialog::getSaveFileName(this, tr("Save Octane draft"), {}, tr("Octane drafts (*.json)"));
        if(path.isEmpty()) return;
        if(!path.endsWith(".json", Qt::CaseInsensitive)) path += ".json";
        QJsonArray values;
        for(const auto* field : stages) values.append(field->currentData().toInt());
        const QJsonObject draft{{"count", stage_count->value()}, {"stages", values},
                                {"rate", polling_rate->currentData().toInt()}};
        const auto contents = QJsonDocument(draft).toJson();
        QSaveFile file(path);
        if(!file.open(QIODevice::WriteOnly) || file.write(contents) != contents.size() || !file.commit())
        {
            show_status(file.errorString());
            return;
        }
        show_status(tr("Draft saved."));
    }

    std::function<void(Request)> submit;
    std::array<QComboBox*, 8> stages{};
    QSpinBox* stage_count;
    QSpinBox* active_stage;
    QComboBox* polling_rate;
    QLabel* live;
    QLabel* status;
    QPushButton* refresh;
    QPushButton* set_rate;
    QPushButton* set_stage;
    QPushButton* set_table;
};
} // namespace octane
