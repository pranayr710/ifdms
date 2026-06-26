package com.ifdms.controllers;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import javafx.application.Platform;
import javafx.fxml.FXML;
import javafx.scene.control.Label;
import javafx.scene.layout.VBox;
import javafx.scene.paint.Color;
import javafx.scene.shape.Circle;
import javafx.scene.shape.StrokeLineCap;

public class DashboardController {

    @FXML private VBox rootVBox;
    @FXML private Circle scoreRing;
    @FXML private Label scoreLabel;
    @FXML private Label intentLabel;
    @FXML private Label activeWindowLabel;
    @FXML private Label streakLabel;

    @FXML
    public void initialize() {
        // Setup initial circle properties
        scoreRing.setStrokeWidth(12);
        scoreRing.setStrokeLineCap(StrokeLineCap.ROUND);
        scoreRing.setFill(Color.TRANSPARENT);
        scoreRing.setStroke(Color.web("#4A90E2"));
        // stroke dash array to make it look like a dashed meter
        scoreRing.getStrokeDashArray().addAll(10d, 5d);
    }

    public void processMessage(String rawJson) {
        try {
            JsonObject json = JsonParser.parseString(rawJson).getAsJsonObject();
            String type = json.get("type").getAsString();
            
            if ("state_update".equals(type)) {
                JsonObject payload = json.getAsJsonObject("payload");
                
                int currScore = payload.get("current_score").getAsInt();
                String label = payload.get("label").getAsString();
                String colorHex = payload.get("ambient_color").getAsString();
                String windowTitle = payload.get("active_window").getAsString();
                int streakMin = payload.get("streak_min").getAsInt();

                // Update UI on JavaFX App Thread
                Platform.runLater(() -> {
                    scoreLabel.setText(String.valueOf(currScore));
                    intentLabel.setText(label);
                    intentLabel.setTextFill(Color.web(colorHex));
                    scoreRing.setStroke(Color.web(colorHex));
                    
                    if (windowTitle.length() > 40) {
                        activeWindowLabel.setText(windowTitle.substring(0, 37) + "...");
                    } else {
                        activeWindowLabel.setText(windowTitle);
                    }
                    
                    streakLabel.setText("Streak: " + streakMin + " min");
                    rootVBox.setStyle("-fx-background-color: #12121A; -fx-padding: 20; -fx-border-color: " + colorHex + "; -fx-border-width: 2px; -fx-border-radius: 10px; -fx-background-radius: 10px;");
                });
            } else if ("trigger_intervention".equals(type)) {
                JsonObject payload = json.getAsJsonObject("payload");
                String message = payload.get("message").getAsString();
                int tier = payload.get("tier").getAsInt();
                
                Platform.runLater(() -> {
                     activeWindowLabel.setText("INTERVENTION: " + message);
                     activeWindowLabel.setTextFill(Color.web("#E74C3C"));
                });
            }
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
}
