import tkinter as tk
import os
from PIL import Image, ImageTk
import math


window = tk.Tk()
window.title("Willkommen")
window.geometry("700x700")


# Bild laden
original_bild = Image.open(
    os.path.join("Assets", "NotizenFoto.png")
)

original_groesse = original_bild.size


# Startbild für Tkinter
start_bild = ImageTk.PhotoImage(original_bild)


fotolabel = tk.Label(
    window,
    image=start_bild
)

fotolabel.image = start_bild


def kreisigesreinkommen():

    mittelpunkt_x = 350
    mittelpunkt_y = 350

    radius = 300
    winkel = 0


    def kreisen(winkel):

        x = mittelpunkt_x + radius * math.cos(math.radians(winkel))
        y = mittelpunkt_y + radius * math.sin(math.radians(winkel))


        fotolabel.place(
            x=x,
            y=y,
            anchor="center"
        )


        winkel += 5


        if winkel <= 360:
            window.after(
                10,
                lambda: kreisen(winkel)
            )

        else:
            zur_mitte(x, y)



    def zur_mitte(x, y):

        ziel_x = mittelpunkt_x
        ziel_y = mittelpunkt_y


        neue_x = x + (ziel_x - x) * 0.08
        neue_y = y + (ziel_y - y) * 0.08


        fotolabel.place(
            x=neue_x,
            y=neue_y,
            anchor="center"
        )


        if abs(ziel_x - neue_x) < 1 and abs(ziel_y - neue_y) < 1:

            fotolabel.place(
                x=ziel_x,
                y=ziel_y,
                anchor="center"
            )

            zoom()
            return


        window.after(
            10,
            lambda: zur_mitte(neue_x, neue_y)
        )



    def zoom():

        aktuelle_groesse = fotolabel.image.width()


        if aktuelle_groesse < original_groesse[0] * 2:


            neue_groesse = int(
                aktuelle_groesse * 1.08
            )


            bild = original_bild.resize(
                (neue_groesse, neue_groesse),
                Image.LANCZOS
            )


            neues_bild = ImageTk.PhotoImage(bild)

            fotolabel.configure(
                image=neues_bild
            )

            fotolabel.image = neues_bild


            window.after(
                20,
                zoom
            )


        else:
            zurueck()



    def zurueck():

        aktuelle_groesse = fotolabel.image.width()


        if aktuelle_groesse > original_groesse[0]:


            neue_groesse = int(
                aktuelle_groesse * 0.92
            )


            bild = original_bild.resize(
                (neue_groesse, neue_groesse),
                Image.LANCZOS
            )


            neues_bild = ImageTk.PhotoImage(bild)

            fotolabel.configure(
                image=neues_bild
            )

            fotolabel.image = neues_bild


            window.after(
                20,
                zurueck
            )


        else:

            # finale Position
            fotolabel.place(
                x=mittelpunkt_x,
                y=mittelpunkt_y,
                anchor="center"
            )



    kreisen(winkel)



losgehts_button = tk.Button(
    window,
    text="Los geht's!",
    command=kreisigesreinkommen
)

losgehts_button.pack(pady=20)



fotolabel.place(
    x=350,
    y=350,
    anchor="center"
)


window.mainloop()