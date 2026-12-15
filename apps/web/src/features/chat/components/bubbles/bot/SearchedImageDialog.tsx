import { Modal } from "@heroui/react";
import Image from "next/image";
import { modalVariants } from "@/components/shared/controlVariants";
import { useImageDialog } from "@/stores/uiStore";

export default function SearchedImageDialog() {
  const { isOpen, selectedImage, closeDialog } = useImageDialog();

  return (
    <Modal isOpen={isOpen} onOpenChange={closeDialog}>
      <Modal.Backdrop>
        <Modal.Container>
          <Modal.Dialog
            className={modalVariants({
              size: "5xl",
              className: "h-full max-w-5xl text-foreground dark",
            })}
          >
            {/* The body overlaps the dialog corner the close button sits in and paints after it. */}
            <Modal.CloseTrigger aria-label="Close" className="z-10" />
            <Modal.Body className="relative h-[80vh] overflow-auto">
              {selectedImage && (
                // Opened on search results and browser screenshots from any host, which remotePatterns cannot list.
                <Image
                  src={selectedImage}
                  unoptimized
                  alt="Search result image"
                  fill
                  sizes="(max-width: 1024px) 100vw, 944px"
                  className="h-full w-full rounded-lg object-contain p-10"
                  priority
                />
              )}
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
