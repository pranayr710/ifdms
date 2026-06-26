package com.ifdms;

import com.ifdms.controllers.DashboardController;
import com.ifdms.network.WsClient;
import javafx.application.Application;
import javafx.application.Platform;
import javafx.fxml.FXMLLoader;
import javafx.scene.Parent;
import javafx.scene.Scene;
import javafx.scene.paint.Color;
import javafx.stage.Stage;
import javafx.stage.StageStyle;

public class App extends Application {
    private WsClient wsClient;

    @Override
    public void start(Stage stage) throws Exception {
        FXMLLoader loader = new FXMLLoader(getClass().getResource("/fxml/dashboard.fxml"));
        Parent root = loader.load();
        
        DashboardController controller = loader.getController();

        Scene scene = new Scene(root, 340, 500);
        scene.setFill(Color.TRANSPARENT);
        
        // Window drag handling
        final double[] xOffset = {0};
        final double[] yOffset = {0};
        
        root.setOnMousePressed(event -> {
            xOffset[0] = event.getSceneX();
            yOffset[0] = event.getSceneY();
        });
        
        root.setOnMouseDragged(event -> {
            stage.setX(event.getScreenX() - xOffset[0]);
            stage.setY(event.getScreenY() - yOffset[0]);
        });
        
        stage.initStyle(StageStyle.TRANSPARENT);
        stage.setScene(scene);
        stage.setAlwaysOnTop(true);
        stage.show();
        
        new Thread(() -> {
            boolean connected = false;
            while (!connected) {
                try {
                    System.out.println("Connecting to Python Daemon via WebSockets...");
                    wsClient = new WsClient("ws://127.0.0.1:8765", message -> {
                        controller.processMessage(message);
                    });
                    wsClient.connectBlocking();
                    if (wsClient.isOpen()) {
                        connected = true;
                    }
                } catch (Exception e) {
                    System.err.println("Daemon offline. Retrying in 2 seconds...");
                    try { Thread.sleep(2000); } catch (InterruptedException ie) { return; }
                }
            }
        }).start();

        stage.setOnCloseRequest(e -> {
            if (wsClient != null && wsClient.isOpen()) {
                wsClient.close();
            }
            Platform.exit();
            System.exit(0);
        });
    }

    public static void main(String[] args) {
        launch(args);
    }
}
